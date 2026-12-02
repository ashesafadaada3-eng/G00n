"""Miniatury, ktorych u zrodla juz nie ma (404/410 albo atrapa zamiast obrazka).

Proxy miniatur (app/api/stream_proxy.py) zapisuje taki adres, a budowanie list i szczegolow
sceny (app/api/scenes.py) pomija go i bierze miniature z innego zrodla tej samej sceny.
Najczesciej po scaleniu scen: zachowana scena dostaje starszy upload z tego samego tuba,
ktorego plik tuba juz skasowala, i to on wypadal jako pierwszy (zgloszenie 9a5d2416,
20.11.2026, porntrex 3341659 oddaje 404 z domu i z serwera). Tylko 404 i 410: 403/429 to
zwykle blokada adresu, ktora proxy obchodzi osobno, a 5xx bywa chwilowe.

Klucz to md5 adresu (adresy maja do 2 tys. znakow), w zapytaniu jedna tablica = ANY.
"""
from __future__ import annotations

import hashlib
import logging
import threading

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

# Juz zapisane w tym procesie: kafelek z martwa miniatura wraca na kazdej liscie, a zapis
# wystarczy raz.
_seen: set[str] = set()
_lock = threading.Lock()
_SEEN_MAX = 50_000


def _hash(url: str) -> str:
    return hashlib.md5(url.encode("utf-8")).hexdigest()


def remember(url: str, status: int) -> None:
    """Zapis w tle, nie blokuje odpowiedzi proxy."""
    if not url or status not in (404, 410):
        return
    h = _hash(url)
    with _lock:
        if h in _seen:
            return
        if len(_seen) > _SEEN_MAX:
            _seen.clear()
        _seen.add(h)
    threading.Thread(target=_store, args=(h, url[:2048], status), daemon=True).start()


def _store(h: str, url: str, status: int) -> None:
    from app.db import session_scope

    try:
        with session_scope() as s:
            s.execute(
                text(
                    "INSERT INTO dead_thumbnails (url_hash, url, status) VALUES (:h, :u, :s) "
                    "ON CONFLICT (url_hash) DO UPDATE SET seen_at = now(), status = EXCLUDED.status"
                ),
                {"h": h, "u": url, "s": status},
            )
    except Exception:  # pragma: no cover - obronnie, miniatura to nie powod do bledu
        log.info("dead_thumbs: zapis nieudany dla %s", url[:120], exc_info=True)


def dead_among(session: Session, urls) -> set[str]:
    """Ktore z podanych adresow sa martwe. Pusty zbior przy bledzie (lista ma sie wyswietlic)."""
    by_hash = {_hash(u): u for u in {u for u in urls if u}}
    if not by_hash:
        return set()
    try:
        with session.begin_nested():
            rows = session.execute(
                text("SELECT url_hash FROM dead_thumbnails WHERE url_hash = ANY(:h)"),
                {"h": list(by_hash)},
            ).scalars()
            return {by_hash[h] for h in rows}
    except Exception:
        log.info("dead_thumbs: odczyt nieudany", exc_info=True)
        return set()
