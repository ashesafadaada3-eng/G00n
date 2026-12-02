"""Cykliczne sprzatanie martwych zrodel sxyprn, eporner i sxyland (2026-09-19).

Oba serwisy kasuja filmy szybko i po cichu: strona dalej odpowiada 200, tylko z
komunikatem ("Post Not Found" na sxyprn, "Video has been deleted" na eporner). Probka
2026-09-19: 57% zywych w bazie zrodel sxyprn w wieku 10-40 dni i 22% eporner bylo juz
usunietych. W apce to puste kafelki i "the tube removed this video" po kliknieciu.
sxyland (od 10.2026 na nowplay) traci pliki jeszcze szybciej: 2026-10-27 11 z 15 wpisow z
ostatnich 30 dni pokazywalo zastepczy film nowplay, w tym wpis sprzed dwoch dni.

Dwie drogi, ktore sie uzupelniaja:
- app/dead_sources.py oznacza to, co ktos wlasnie przewija (sygnal z proxy miniatur),
- ten job co kilka godzin sprawdza porcje reszty: polowe z ostatnich 30 dni, bo tam
  kasowanie jest najczestsze, polowe losowo ze starszych. Bez kursora i bez stanu: kazdy
  przebieg bierze tylko zywe zrodla, wiec oznaczone same wypadaja z puli.

Oznaczamy tylko przy pewnym sygnale (komunikat o usunieciu albo 404 strony). Siec, timeout,
rate-limit i strona bez playera to "nie wiadomo" i zrodlo zostaje. Wolno i grzecznie
(3 watki, odstep przed kazdym pobraniem), bo sxyprn to nasze najczesciej ogladane zrodlo i
ban IP bylby gorszy niz martwe kafelki. Pelny przebieg po zaleglosciach:
scripts/tube_reap_dead.py.
"""
from __future__ import annotations

import collections
import logging
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.db import session_scope
from app.dead_sources import mark_dead_where

log = logging.getLogger(__name__)

_CONCURRENCY = 3
_SPACING_SEC = 0.5
# Gorny udzial martwych w probie, powyzej ktorego przebieg niczego nie oznacza.
_MAX_DEAD_SHARE = 0.3
_TIMEOUT = 20.0
_ALIVE, _DEAD, _UNKNOWN = "alive", "dead", "unknown"


def _probe_sxyprn(page_url: str) -> str:
    from app.extractors._models import HosterDead
    from app.extractors.tubes import sxyprn

    try:
        res = sxyprn.extract(page_url, timeout=_TIMEOUT)
    except HosterDead:
        return _DEAD
    except Exception:
        return _UNKNOWN
    return _ALIVE if res and getattr(res[0], "link", None) else _UNKNOWN


def _probe_eporner(page_url: str) -> str:
    from app.extractors._fetch import fetch_tube_html
    from app.extractors._models import TubePageError
    from app.extractors.tubes.eporner import is_deleted_page

    try:
        html = fetch_tube_html(page_url, timeout=_TIMEOUT)
    except TubePageError as e:
        return _DEAD if e.status_code in (404, 410) else _UNKNOWN
    except Exception:
        return _UNKNOWN
    if is_deleted_page(html):
        return _DEAD
    return _ALIVE if "EP.video.player.vid" in html else _UNKNOWN


def _probe_sxyland(page_url: str) -> str:
    """Martwy tylko wtedy, gdy wszystkie odtwarzacze to nowplay i kazdy podstawia zastepczy
    film. Starsze wpisy na xtapes i innych hosterach pomijamy: ich sprawdzenie to yt-dlp
    po kazdej ramce, a o skasowaniu nie mowia nic pewnego."""
    from app.extractors._fetch import fetch_tube_html
    from app.extractors._models import HosterDead, TubePageError
    from app.extractors.tubes import _embed_iframe

    try:
        html = fetch_tube_html(page_url, timeout=_TIMEOUT)
    except TubePageError as e:
        return _DEAD if e.status_code in (404, 410) else _UNKNOWN
    except Exception:
        return _UNKNOWN
    players = [
        m.group("url") for m in _embed_iframe.ANY_IFRAME_RE.finditer(html)
        if _embed_iframe._is_player_iframe(m.group("url"))
    ]
    if not players or not all("nowplay." in u.lower() for u in players):
        return _UNKNOWN
    try:
        res = _embed_iframe.extract(page_url, timeout=_TIMEOUT, page_html=html)
    except HosterDead:
        return _DEAD
    except Exception:
        return _UNKNOWN
    return _ALIVE if res else _UNKNOWN


# origin -> (powod, sonda, gorny limit na przebieg). sxyland odpowiada po ~4 s na strone,
# przy 1500 zrodlach sam zjadalby limit 60 min calego zadania.
_PROBES = {
    "tube:sxyprncom": ("sxyprn-reap: Post Not Found", _probe_sxyprn, None),
    "tube:epornercom": ("eporner-reap: video has been deleted", _probe_eporner, None),
    "tube:sxylandcom": ("sxyland-reap: nowplay podstawia zastepczy film", _probe_sxyland, 300),
}


def _pick(origin: str, per_run: int) -> list[tuple[str, str]]:
    half = per_run // 2
    with session_scope() as s:
        recent = s.execute(
            text(
                "SELECT id::text, page_url FROM playback_sources "
                "WHERE origin = :o AND dead_at IS NULL AND page_url IS NOT NULL "
                "AND created_at > now() - interval '30 days' ORDER BY random() LIMIT :n"
            ),
            {"o": origin, "n": half},
        ).all()
        older = s.execute(
            text(
                "SELECT id::text, page_url FROM playback_sources "
                "WHERE origin = :o AND dead_at IS NULL AND page_url IS NOT NULL "
                "AND created_at <= now() - interval '30 days' ORDER BY random() LIMIT :n"
            ),
            {"o": origin, "n": per_run - len(recent)},
        ).all()
    return [(r[0], r[1]) for r in recent + older]


def run_dead_reap(*, per_origin: int = 2000) -> dict[str, dict[str, int]]:
    """Sprawdza po `per_origin` zywych zrodel kazdego serwisu z _PROBES, oznacza usuniete."""
    out: dict[str, dict[str, int]] = {}
    for origin, (reason, probe, cap) in _PROBES.items():
        t0 = time.time()
        rows = _pick(origin, min(per_origin, cap or per_origin))
        cnt: collections.Counter = collections.Counter()
        dead_ids: list[str] = []

        def work(row: tuple[str, str], _probe=probe) -> tuple[str, str]:
            time.sleep(_SPACING_SEC)
            return row[0], _probe(row[1])

        with ThreadPoolExecutor(max_workers=_CONCURRENCY) as pool:
            for sid, verdict in pool.map(work, rows):
                cnt[verdict] += 1
                if verdict == _DEAD:
                    dead_ids.append(sid)
        marked = 0
        # Bezpiecznik: zwykle martwe jest ok. 7% proby (150 z 2000, 10.2026). Duzo wiecej
        # naraz to zmiana szablonu albo przeprowadzka strony, nie kasowanie filmow; wtedy
        # nic nie oznaczamy i zglaszamy blad (przeglad kodu 2.11.2026).
        if len(rows) >= 200 and len(dead_ids) > _MAX_DEAD_SHARE * len(rows):
            log.error(
                "dead-reap %s: %d z %d wyglada na martwe (ponad %.0f%%), nic nie oznaczam",
                origin, len(dead_ids), len(rows), _MAX_DEAD_SHARE * 100,
            )
            dead_ids = []
        for i in range(0, len(dead_ids), 500):
            marked += mark_dead_where(
                "id = ANY(CAST(:ids AS uuid[]))", {"ids": dead_ids[i : i + 500]}, reason
            )
        out[origin] = {"checked": len(rows), **cnt, "marked": marked}
        log.info("dead-reap %s: %s w %.0f s", origin, out[origin], time.time() - t0)
    return out
