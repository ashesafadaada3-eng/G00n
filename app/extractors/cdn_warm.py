"""Rozgrzewanie CDN porntrex i watchporn przy otwarciu sceny (zgloszenie 8d554535, 2026-11-12).

CDN porntrex (pcdn.cdntrex.com) trzyma w pamieci tylko czesc plikow. Zimny kawalek pliku
oddaje po 10-16 s, a czasem wcale (404 albo 502 po ok. 14 s). Telemetria z 7 dni: porntrex
90% udanych startow, mediana startu 5,8 s, 40% startow ponad 8 s (xvideos: 1,3 s i 1%).
watchporn ma ten sam silnik i 35% startow ponad 8 s.

Pomiar 12.11: kawalek obudzony z serwera przychodzil potem na lacze domowe w Polsce w 0,2 s
(kontrolny zimny 11 s), czyli CDN ma jedna wspolna pamiec. Ciepla robi sie tylko okolica
zapytania (+5 MB jeszcze tak, +40 MB juz nie), wiec rozgrzewamy START pliku, nie przewijanie.
Dwa rozwiazania tej samej strony daja identyczny podpisany adres (expires i md5), wiec
telefon dostaje dokladnie ten plik, ktory obudzil serwer.

Kiedy: GET /scenes/{id}, czyli otwarcie szczegolow sceny w apce. Zanim ktos wybierze jakosc
i nacisnie play, mija kilka sekund i CDN zdazy. Pliki sa faststart (moov 0,6-1 MB na
poczatku), wiec 64 KB z 0 i z 4 MB w kazdej jakosci. Wideo NIE idzie przez serwer: to dwa
male zapytania na jakosc, raz na 10 minut na strone, w osobnej malej puli watkow.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from curl_cffi import requests as _cf_requests

from app.extractors._fetch import _DEFAULT_IMPERSONATE, _DEFAULT_UA

log = logging.getLogger(__name__)

#: origin zrodla -> sitetag ekstraktora
WARM_ORIGINS = {"tube:porntrexcom": "porntrexcom", "tube:watchporn": "watchporn"}
WARM_OFFSETS = (0, 4_000_000)
_WARM_BYTES = 65536
_TTL_SEC = 600.0
_MAX_PENDING = 12
_MAX_QUALITIES = 3

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="cdn-warm")
_lock = threading.Lock()
_recent: dict[str, float] = {}
_pending = 0


def warm_sources(sources) -> int:
    """`sources`: obiekty z `origin` i `page_url` (zrodla sceny). Zwraca, ile stron poszlo
    do rozgrzania. Nie blokuje: rozwiazanie i zapytania ida w tle."""
    global _pending
    queued = 0
    now = time.monotonic()
    for src in sources:
        sitetag = WARM_ORIGINS.get(getattr(src, "origin", None) or "")
        page = getattr(src, "page_url", None)
        if not sitetag or not page:
            continue
        with _lock:
            if _pending >= _MAX_PENDING or _recent.get(page, -_TTL_SEC) > now - _TTL_SEC:
                continue
            _recent[page] = now
            if len(_recent) > 5000:
                for k in [k for k, t in _recent.items() if t <= now - _TTL_SEC]:
                    del _recent[k]
            _pending += 1
        _pool.submit(_warm_page, sitetag, page)
        queued += 1
    return queued


def _warm_page(sitetag: str, page_url: str) -> None:
    global _pending
    from app.extractors import try_extract

    try:
        links = [
            s for s in (try_extract(sitetag, page_url) or [])
            if s.link and "/get_file/" not in s.link  # nierozwiazany get_file to token jednorazowy
        ][:_MAX_QUALITIES]
        t0 = time.monotonic()
        for s in links:
            for off in WARM_OFFSETS:
                _touch(s.link, s.referer, off)
        log.info("cdn-warm %s: %d jakosci w %.1f s", page_url[-50:], len(links), time.monotonic() - t0)
    except Exception as e:  # rozgrzewanie nigdy nie moze psuc niczego innego
        log.info("cdn-warm %s nieudane: %s", page_url[-50:], e)
    finally:
        with _lock:
            _pending -= 1


def _touch(url: str, referer: str | None, offset: int) -> None:
    try:
        r = _cf_requests.get(
            url,
            headers={
                "Range": f"bytes={offset}-{offset + _WARM_BYTES - 1}",
                "Referer": referer or "",
                "User-Agent": _DEFAULT_UA,
            },
            timeout=30,
            impersonate=_DEFAULT_IMPERSONATE,
            allow_redirects=True,
        )
        r.close()
    except Exception as e:
        log.debug("cdn-warm touch %s@%d: %s", url[:60], offset, e)
