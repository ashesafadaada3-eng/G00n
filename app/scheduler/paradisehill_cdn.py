"""Serwer wideo paradisehill: gdy lezy, chowamy zrodla jego filmow, gdy wroci, oddajemy.

paradisehill trzyma czesci filmow na jednym hoscie (v1.paradisehill.cc). Od 2026-10-22 ten
host odrzuca polaczenia na wszystkich portach, takze ich wlasnemu odtwarzaczowi i przez
proxy z UK, a strona dalej go podaje. W apce konczylo sie to timeoutem odtwarzacza po 10 s,
a 1840 z 3767 filmow z paradisehill nie mialo zadnego innego zrodla.

Host bierzemy ze stron filmow, nie z kodu, wiec przeprowadzka na inny serwer tez zostanie
zauwazona. Zmiana stanu tylko przy pewnym wyniku: co najmniej dwa sprawdzone filmy i
wszystkie w ta sama strone.

Per host, nie hurtem (przeglad kodu 2.11.2026): zrodlo w bazie to sam adres strony, host
czesci jest dopiero na stronie (`var videoList`). Wczesniej najnowsze filmy decydowaly o
wszystkich, wiec przy dwoch serwerach zywy chowal filmy z drugiego albo oddawal martwe.
Teraz:
  - werdykt per host z najnowszych i losowych zywych filmow (host, ktory strona podaje teraz);
  - chowamy tylko zrodla, ktorych strona wskazuje padniety host, z hostem w dead_reason
    (`paradisehill-cdn-down:<host>`), zeby po powrocie zdjac tylko te i nie ruszac
    oznaczen z 410 i zglosen;
  - oddajemy grupe (jedna wartosc dead_reason), gdy jej filmy znowu sie odtwarzaja.
"""
from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import httpx
from sqlalchemy import text

from app.db import session_scope

log = logging.getLogger(__name__)

REASON = "paradisehill-cdn-down"
_SAMPLE = 5
_TIMEOUT = 15.0
# Host per strona przy chowaniu: limit czasu na przebieg, reszta w nastepnym (co 30 min).
_LOOKUP_BUDGET_SEC = 600.0
_LOOKUP_WORKERS = 4
_LOOKUP_CHUNK = 40
_HOST_TTL_SEC = 24 * 3600.0
# Zrodla z origin paradisehill bywaja stronami innych serwisow (stare scalenia), te
# odtwarzaja sie przez WebView i serwer paradisehill ich nie dotyczy.
_OWN_PAGES = "page_url LIKE '%paradisehill.cc/%'"

# Host czesci per strona ("" = film bez videoList), z czasem odczytu. Przy awarii kazda
# strona jest pobierana raz na dobe, nie co 30 min; po restarcie workera od nowa.
_HOSTS: dict[str, tuple[str, float]] = {}


def _part_plays(url: str, referer: str) -> bool:
    try:
        r = httpx.get(
            url,
            headers={"User-Agent": "Mozilla/5.0", "Referer": referer, "Range": "bytes=0-1"},
            timeout=_TIMEOUT,
            follow_redirects=True,
        )
    except httpx.HTTPError:
        return False
    return r.status_code in (200, 206)


def _first_part(page: str) -> str | None:
    """Adres pierwszej czesci ("" = film bez videoList), None gdy strona nie odpowiada.
    Zapamietuje host strony."""
    from app.connectors.paradisehill import fetch_and_extract_parts

    try:
        parts = fetch_and_extract_parts(page)
    except Exception as e:
        log.info("paradisehill-cdn: strona %s: %s", page, e)
        return None
    url = parts[0][0] if parts else ""
    host = (urlparse(url).hostname or "") if url else ""
    _HOSTS[page] = (host, time.monotonic())
    return url


def _cached_host(page: str) -> str | None:
    hit = _HOSTS.get(page)
    if hit is None or time.monotonic() - hit[1] >= _HOST_TTL_SEC:
        return None
    return hit[0]


def _probe(page: str) -> tuple[str, bool] | None:
    """(host, czy pierwsza czesc sie odtwarza) albo None, gdy film nic nie mowi o serwerze
    (strona nie odpowiada albo brak videoList, czyli film tylko dla zalogowanych)."""
    url = _first_part(page)
    host = urlparse(url).hostname if url else None
    if not host:
        return None
    return host, _part_plays(url, page)


def verdict(results: list[bool]) -> bool | None:
    """True = dziala, False = lezy, None = za malo albo wynik mieszany (nie ruszamy)."""
    if len(results) < 2 or 0 < sum(results) < len(results):
        return None
    return all(results)


def _samples() -> tuple[list[str], dict[str, list[str]]]:
    """Zywe strony do werdyktu per host (najnowsze i losowe) oraz schowane per dead_reason."""
    with session_scope() as session:
        live = session.execute(
            text(
                f"(SELECT page_url FROM movie_playback_sources WHERE origin = 'paradisehill' "
                f"AND {_OWN_PAGES} AND dead_at IS NULL ORDER BY created_at DESC LIMIT :n) UNION "
                f"(SELECT page_url FROM movie_playback_sources WHERE origin = 'paradisehill' "
                f"AND {_OWN_PAGES} AND dead_at IS NULL ORDER BY random() LIMIT :n)"
            ),
            {"n": _SAMPLE},
        ).scalars().all()
        hidden = session.execute(
            text(
                "SELECT dead_reason, page_url FROM (SELECT dead_reason, page_url, row_number() "
                "OVER (PARTITION BY dead_reason ORDER BY created_at DESC) AS rn "
                "FROM movie_playback_sources WHERE origin = 'paradisehill' "
                "AND dead_reason LIKE :p) x WHERE rn <= :n"
            ),
            {"p": REASON + "%", "n": _SAMPLE},
        ).all()
    groups: dict[str, list[str]] = defaultdict(list)
    for reason, page in hidden:
        groups[reason].append(page)
    return list(live), dict(groups)


def _live_rows() -> list[tuple[uuid.UUID, str]]:
    with session_scope() as session:
        return [
            (r.id, r.page_url)
            for r in session.execute(
                text(
                    f"SELECT id, page_url FROM movie_playback_sources "
                    f"WHERE origin = 'paradisehill' AND {_OWN_PAGES} AND dead_at IS NULL "
                    f"ORDER BY created_at DESC"
                )
            ).all()
        ]


def _mark(ids: list[uuid.UUID], host: str) -> int:
    with session_scope() as session:
        return session.execute(
            text(
                "UPDATE movie_playback_sources SET dead_at = now(), dead_reason = :r "
                "WHERE id = ANY(:ids) AND dead_at IS NULL"
            ),
            {"r": f"{REASON}:{host}", "ids": ids},
        ).rowcount or 0


def _revive(reason: str) -> int:
    with session_scope() as session:
        return session.execute(
            text(
                "UPDATE movie_playback_sources SET dead_at = NULL, dead_reason = NULL "
                "WHERE origin = 'paradisehill' AND dead_reason = :r"
            ),
            {"r": reason},
        ).rowcount or 0


def _hide(down: set[str]) -> dict[str, int]:
    """Chowa zywe zrodla, ktorych strona podaje padniety host. Strony bez znanego hosta
    sprawdzamy od najnowszych, w limicie czasu; reszta dojdzie w kolejnych przebiegach."""
    rows = _live_rows()
    unknown = [page for _, page in rows if _cached_host(page) is None]
    deadline = time.monotonic() + _LOOKUP_BUDGET_SEC
    with ThreadPoolExecutor(max_workers=_LOOKUP_WORKERS) as ex:
        for i in range(0, len(unknown), _LOOKUP_CHUNK):
            if time.monotonic() > deadline:
                log.info("paradisehill-cdn: limit czasu, %d stron bez hosta", len(unknown) - i)
                break
            list(ex.map(_first_part, unknown[i:i + _LOOKUP_CHUNK]))
    by_host: dict[str, list[uuid.UUID]] = defaultdict(list)
    for pid, page in rows:
        host = _cached_host(page)
        if host in down:
            by_host[host].append(pid)
    return {host: _mark(ids, host) for host, ids in by_host.items()}


def run_paradisehill_cdn_watch() -> dict:
    live, hidden = _samples()

    by_host: dict[str, list[bool]] = defaultdict(list)
    for page in live:
        if (res := _probe(page)) is not None:
            by_host[res[0]].append(res[1])
    # Schowane: werdykt per grupa (te filmy znowu graja?), a ich obecny host wchodzi tez do
    # werdyktu hosta, wiec nowe filmy z padnietego hosta dalej sie chowaja.
    by_group: dict[str, list[bool]] = defaultdict(list)
    for reason, pages in hidden.items():
        for page in pages:
            if (res := _probe(page)) is not None:
                by_host[res[0]].append(res[1])
                by_group[reason].append(res[1])

    down = {h for h, res in by_host.items() if verdict(res) is False}
    out = {
        "checked": {h: f"{sum(res)}/{len(res)}" for h, res in by_host.items()},
        "down": sorted(down),
        "marked": 0,
        "revived": 0,
    }
    for reason, res in by_group.items():
        if verdict(res):
            n = _revive(reason)
            out["revived"] += n
            if n:
                log.warning("paradisehill-cdn: %s znowu gra, przywrocono %d zrodel", reason, n)
    if down:
        for host, n in _hide(down).items():
            out["marked"] += n
            if n:
                log.warning("paradisehill-cdn: serwer %s nie odpowiada, ukryto %d zrodel", host, n)
    return out
