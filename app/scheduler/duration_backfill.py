"""Dolicza brakującą długość scenom ze stron tubów, paczkami.

Po co i dlaczego tylko wybrane originy: `app/models/duration_backfill_queue.py`.
W skrócie: bez długości scena wypada z feedu, bo `duration_sec >= 60` nie jest prawdą
dla NULL, a zła długość jest gorsza niż brak, bo dedup opiera się na niej najmocniej.
Stąd wyłącznie wzorce punktowe z `ORIGIN_DURATION_RESOLVERS`.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.db import session_scope
from app.resolve.gates import short_reason
from app.extractors.duration_extract import (
    ORIGIN_DURATION_RESOLVERS,
    extract_duration_for_origin,
)

log = logging.getLogger(__name__)

# Po tylu nieudanych próbach odkładamy wiersz. Strony bywają skasowane i nie ma sensu
# wracać do nich w kółko, blokując kolejkę.
_MAX_ATTEMPTS = 3
_DEFAULT_BATCH = 500
# Sześć wątków na paczkę, a paczki są rozłożone w czasie przez scheduler. Pobrania
# rozkładają się na trzy różne serwisy, więc żaden nie dostaje serii pod rząd.
_CONCURRENCY = 6
_FETCH_TIMEOUT = 20.0
# Gorny limit na paczke (co 5 min) dla serwisow, ktore licza zapytania. porndish: 38 tys.
# wierszy wrzuconych 5.11.2026 18:46 dalo ok. 150 stron na paczke, wieczorem Cloudflare
# zaczal dawac VPS-owi wyzwanie i do rana poszlo ponad 30 tys. zapytan bez jednego wyniku.
# youporn: 26 tys. zaleglych scen (22.11.2026), strona ok. 560 KB; 100 na paczke to doba.
_ORIGIN_BATCH_CAP = {"tube:porndishcom": 20, "tube:youporncom": 100}
# Origin, ktory mimo proxy odrzuca wiekszosc stron paczki, odpoczywa tyle; proby sie nie
# licza. Pojedyncza odrzucona strona to zwykla nieudana proba: porndish ma wpisy z blokada
# Cloudflare "Attention Required" dla kazdego IP, takze przez proxy (6.11.2026).
# Godzina, nie 6 h: blokada z 21.11 19:35 minela po kilku godzinach, a nowe sceny porndish
# czekaly bez dlugosci do konca przerwy (poza feedem, zgloszenie 51b5e936). Przy limicie
# 20 stron na paczke trwajaca blokada kosztuje najwyzej 20 zapytan na godzine.
_BLOCKED_PAUSE_SEC = 3600.0
_BLOCKED_MIN_ROWS = 3
_paused_until: dict[str, float] = {}


def plan_duration_backfill(limit: int | None = None) -> int:
    """Wrzuca do kolejki sceny bez długości, mające źródło na obsługiwanym originie.

    Idempotentne: `ON CONFLICT DO NOTHING`, więc można wołać wielokrotnie, także po
    dopisaniu nowego originu do `ORIGIN_DURATION_RESOLVERS`.
    """
    origins = sorted(ORIGIN_DURATION_RESOLVERS)
    if not origins:
        return 0
    select_sql = """
        SELECT DISTINCT ON (s.id) s.id, ps.page_url, ps.origin
          FROM scenes s
          JOIN playback_sources ps ON ps.scene_id = s.id
         WHERE s.duration_sec IS NULL
           AND ps.origin = ANY(:origins)
           AND ps.page_url IS NOT NULL
           AND ps.dead_at IS NULL
         ORDER BY s.id, ps.origin
    """
    if limit is not None:
        # LIMIT musi objąć SELECT, nie INSERT, stąd podzapytanie przy ograniczonym planie.
        select_sql = f"SELECT * FROM ({select_sql}) q LIMIT {int(limit)}"
    sql = (
        "INSERT INTO duration_backfill_queue (scene_id, page_url, origin) "
        f"{select_sql} ON CONFLICT (scene_id) DO NOTHING"
    )
    with session_scope() as s:
        n = s.execute(text(sql), {"origins": origins}).rowcount
    log.info("duration-backfill: zaplanowano %d scen (originy: %s)", n, ",".join(origins))
    return n


def _fetch_one(row: tuple) -> tuple:
    """(scene_id, duration|None, gone, blocked). Sieć i parsowanie, bez dotykania bazy.

    `blocked` = Cloudflare dal wyzwanie takze przez proxy. Taka proba nic nie mowi o
    stronie, wiec nie zuzywa limitu prob, a origin dostaje przerwe.

    `gone` = strona odpowiedziała 404/410, więc kolejne próby nic nie dadzą i wiersz
    można zamknąć od razu zamiast odwiedzać martwy adres trzy razy. Błąd sieci, 5xx
    albo 403 (limit, geo) zostają zwykłą nieudaną próbą.
    """
    scene_id, page_url, origin = row
    from app.extractors._fetch import is_challenge_page, page_get

    try:
        if origin == "tube:perverzijacom":
            # Cloudflare blokuje IPv4 VPS-a (403, od 2026-10-14/15); bez proxy kazda proba
            # palila sie i wiersz zamykal po trzech bez dlugosci.
            from app.extractors.tubes.perverzija import fetch_perverzija

            r = fetch_perverzija(page_url, timeout=_FETCH_TIMEOUT)
        elif origin == "tube:porndishcom":
            from app.extractors._models import TubePageError
            from app.extractors.tubes.porndish import fetch_post

            try:
                html, _used = fetch_post(page_url, timeout=_FETCH_TIMEOUT)
            except TubePageError as e:
                code = e.status_code
                return (scene_id, None, code in (404, 410), code in (403, 429))
            if is_challenge_page(html):
                return (scene_id, None, False, True)
            return (scene_id, extract_duration_for_origin(origin, html, page_url), False, False)
        else:
            r = page_get(page_url, timeout=_FETCH_TIMEOUT, follow_redirects=True)
        if is_challenge_page(r.text) or r.status_code == 429:
            return (scene_id, None, False, True)
        if r.status_code in (404, 410):
            return (scene_id, None, True, False)
        if r.status_code >= 400:
            return (scene_id, None, False, False)
        return (scene_id, extract_duration_for_origin(origin, r.text, page_url), False, False)
    except Exception as e:  # pojedyncza strona nie może wywrócić paczki
        log.debug("duration-backfill: %s padlo (%s)", page_url, e)
        return (scene_id, None, False, False)


def store_found_duration(session, *, scene_id, page_url: str, origin: str, duration_sec: int) -> str | None:
    """Zapis dlugosci znalezionej po imporcie. Zwraca powod, gdy to skrot albo klip ponizej
    progu: wtedy wylaczamy TO zrodlo (jak gdyby import go nie wpuscil) i nie ruszamy
    `scenes.duration_sec`, bo scena moze miec obok pelne zrodlo. Wspolne dla kolejki i
    enrich-duration ze SceneDetail (app/resolve/gates.py)."""
    reason = short_reason(duration_sec, origin)
    if reason:
        session.execute(
            text(
                """
                UPDATE playback_sources
                   SET duration_sec = :d, dead_at = now(), dead_reason = :r
                 WHERE scene_id = :id AND page_url = :u AND dead_at IS NULL
                """
            ),
            {"d": duration_sec, "r": reason, "id": scene_id, "u": page_url},
        )
        return reason
    # Warunek na NULL, bo między planem a zapisem scena mogła zostać scalona
    # albo wzbogacona z kanonu, a ten jest wiarygodniejszy niż tube.
    session.execute(
        text("UPDATE scenes SET duration_sec = :d WHERE id = :id AND duration_sec IS NULL"),
        {"d": duration_sec, "id": scene_id},
    )
    session.execute(
        text(
            "UPDATE playback_sources SET duration_sec = :d"
            " WHERE scene_id = :id AND page_url = :u AND duration_sec IS NULL"
        ),
        {"d": duration_sec, "id": scene_id, "u": page_url},
    )
    return None


def _take_batch(session, *, batch: int) -> list[tuple]:
    """Paczka po rowno z kazdego originu, ktory ma jeszcze cos w kolejce.

    Kolejnosc dopisania (`created_at`) jako jedyny klucz oznaczalaby, ze origin dopisany
    pozniej (perverzija, mypornerleak, 2026-10-14) czeka, az 900 tys. wierszy xhamster,
    xvideos i xnxx sie wyczerpie. Zamiast tego limit dzielimy miedzy originy z otwartymi
    wierszami (najmniejsze kolejki dostaja swoj udzial w calosci, reszta dzieli resztę),
    a wewnatrz originu zostaje stary porzadek: najpierw nieprobowane, potem najstarsze.
    """
    remaining = session.execute(
        text(
            """
            SELECT origin, count(*) AS n
              FROM duration_backfill_queue
             WHERE done_at IS NULL AND attempts < :max_attempts
             GROUP BY origin
            """
        ),
        {"max_attempts": _MAX_ATTEMPTS},
    ).fetchall()
    now = time.monotonic()
    pending = sorted(
        (
            (min(int(n), _ORIGIN_BATCH_CAP.get(o, int(n))), o)
            for o, n in remaining
            if n and _paused_until.get(o, 0.0) <= now
        ),
        key=lambda t: t[0],
    )
    rows: list[tuple] = []
    left = batch
    for i, (n, origin) in enumerate(pending):
        quota = min(n, max(1, left // (len(pending) - i)))
        if quota <= 0:
            break
        rows += [
            tuple(r)
            for r in session.execute(
                text(
                    """
                    SELECT scene_id, page_url, origin
                      FROM duration_backfill_queue
                     WHERE origin = :origin AND done_at IS NULL AND attempts < :max_attempts
                     ORDER BY attempts, created_at
                     LIMIT :quota
                    """
                ),
                {"origin": origin, "max_attempts": _MAX_ATTEMPTS, "quota": quota},
            ).fetchall()
        ]
        left -= quota
        if left <= 0:
            break
    return rows


def run_duration_backfill(*, batch: int = _DEFAULT_BATCH) -> dict[str, int]:
    """Bierze paczkę z kolejki, dolicza długość, zapisuje. Pusta kolejka = no-op."""
    with session_scope() as s:
        rows = _take_batch(s, batch=batch)

    if not rows:
        return {"taken": 0, "filled": 0, "missed": 0, "gone": 0}

    with ThreadPoolExecutor(max_workers=_CONCURRENCY) as pool:
        results = list(pool.map(_fetch_one, [tuple(r) for r in rows]))

    origin_of = {r[0]: r[2] for r in rows}
    row_of = {r[0]: (r[1], r[2]) for r in rows}
    retired = 0
    per_origin: dict[str, list[bool]] = {}
    for sid, _d, _g, is_blocked in results:
        per_origin.setdefault(origin_of[sid], []).append(is_blocked)
    paused = {
        o for o, flags in per_origin.items()
        if sum(flags) >= _BLOCKED_MIN_ROWS and sum(flags) * 2 >= len(flags)
    }
    for origin in sorted(paused):
        _paused_until[origin] = time.monotonic() + _BLOCKED_PAUSE_SEC
        log.warning("duration-backfill: %s odrzuca strony mimo proxy, przerwa %.0f h",
                    origin, _BLOCKED_PAUSE_SEC / 3600)
    blocked = [sid for sid, _d, _g, is_b in results if is_b and origin_of[sid] in paused]
    filled = [(sid, dur) for sid, dur, _gone, _b in results if dur]
    gone = [sid for sid, dur, is_gone, _b in results if not dur and is_gone]
    missed = [
        sid for sid, dur, is_gone, is_b in results
        if not dur and not is_gone and not (is_b and origin_of[sid] in paused)
    ]

    with session_scope() as s:
        for scene_id, dur in filled:
            page_url, origin = row_of[scene_id]
            if store_found_duration(s, scene_id=scene_id, page_url=page_url, origin=origin, duration_sec=dur):
                retired += 1
            s.execute(
                text(
                    "UPDATE duration_backfill_queue SET done_at = now() WHERE scene_id = :id"
                ),
                {"id": scene_id},
            )
        if gone:
            s.execute(
                text(
                    """
                    UPDATE duration_backfill_queue
                       SET attempts = :max_attempts, done_at = now()
                     WHERE scene_id = ANY(:ids)
                    """
                ),
                {"ids": gone, "max_attempts": _MAX_ATTEMPTS},
            )
        if missed:
            # Wyczerpane próby zamykamy, żeby kolejka nie kręciła się w kółko na martwych.
            s.execute(
                text(
                    """
                    UPDATE duration_backfill_queue
                       SET attempts = attempts + 1,
                           done_at = CASE WHEN attempts + 1 >= :max_attempts
                                          THEN now() ELSE NULL END
                     WHERE scene_id = ANY(:ids)
                    """
                ),
                {"ids": missed, "max_attempts": _MAX_ATTEMPTS},
            )

    return {
        "taken": len(rows),
        "filled": len(filled),
        "missed": len(missed),
        "gone": len(gone),
        "blocked": len(blocked),
        "retired_short": retired,
    }
