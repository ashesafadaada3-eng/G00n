"""Bramki "to nie jest pelna scena": jedno miejsce dla importu i dla dlugosci dopisanej pozniej.

Do 9.11.2026 bramki krotkich klipow i 8-minutowych skrotow dzialaly tylko w chwili importu
(`app/ingest.py`). Tuby z wyszukiwarki (xvideos, xnxx, xhamster) nie podaja dlugosci, wiec
scena wchodzila bez niej, a dlugosc dopisywala potem kolejka (`duration_backfill`) albo
enrich ze SceneDetail, juz bez bramek. W 14 dni tak weszlo ok. 5,6 tys. klipow ponizej 3 min
i 1,45 tys. skrotow 8 min (przeglad 2026-11-09).

Dlugosc dopisana pozniej, ktora mowi "skrot", wylacza ZRODLO (dead_reason), jak gdyby import
go nie wpuscil. Nie trafia do `scenes.duration_sec`: scena moze miec obok pelne zrodlo, a
skrot dawalby jej zla dlugosc do dedupu.
"""
from __future__ import annotations

import re

from app.config import get_settings

# Oficjalne 8-minutowe skroty scen (Reality Kings, Twistys, Mofos, Bratty Sis), ktore studia
# wrzucaja na tuby. Z pelna scena sie nie lacza (dedup wymaga zgodnej dlugosci), wiec kazdy
# byl osobna scena, zwykle bez studia. Sprawdzone 2026-11-01: na tych tubach ponad 80%
# filmow o dlugosci 7:58-8:02 to nadwyzka ponad sasiednie dlugosci, czyli skroty. eporner,
# xhamster i youporn maja za duzo prawdziwych 8-minutowych filmow, ich nie ruszamy. Dawne
# zrodla oznaczone jako martwe (dead_reason "skrot 8 min"), decyzja Jana 2026-11-01.
TRAILER_8MIN_ORIGINS = frozenset({
    "tube:xvideoscom", "tube:xnxxcom", "tube:porntrexcom", "tube:porn00org",
    "tube:freshpornoorg", "tube:pornmike", "tube:hqpornercom", "tube:vjav",
})
TRAILER_8MIN_SEC = range(478, 483)

REASON_TOO_SHORT = "za krotki klip"
REASON_TRAILER_8MIN = "skrot 8 min"

# Wlasny prog dla serwisow, gdzie krotki film to cala praca, a nie wycinek sceny. rule34video
# (animacje 3D) ma mediane 68 s i przy wspolnym progu 180 s tracil ok. 70% katalogu, wiec
# szukanie konkretnej animacji zwykle nic nie dawalo (zgloszenie 1d552f2a, decyzja Jana
# 2026-11-11). 60 s to prog, ponizej ktorego apka i tak chowa sceny z list.
ORIGIN_MIN_DURATION_SEC = {"tube:rule34video": 60}


def min_duration_for(origin: str | None) -> int:
    """Prog dlugosci dla zrodla; 0 = bez progu (ustawienie wylaczone)."""
    floor = get_settings().min_ingest_duration_sec
    if not floor:
        return 0
    return ORIGIN_MIN_DURATION_SEC.get(origin or "", floor)


def is_too_short(duration_sec: int | None, origin: str | None = None) -> bool:
    floor = min_duration_for(origin)
    return bool(floor) and duration_sec is not None and duration_sec < floor


def is_trailer_8min(duration_sec: int | None, origin: str | None) -> bool:
    return origin in TRAILER_8MIN_ORIGINS and duration_sec in TRAILER_8MIN_SEC


def short_reason(duration_sec: int | None, origin: str | None) -> str | None:
    """Powod, dla ktorego zrodlo tuba o tej dlugosci nie jest pelna scena, albo None."""
    if is_too_short(duration_sec, origin):
        return REASON_TOO_SHORT
    if is_trailer_8min(duration_sec, origin):
        return REASON_TRAILER_8MIN
    return None


# Tagi oznaczajace seks z udzialem dzieci, rysowany (hentai lolicon/shotacon) albo nie.
# Decyzja Jana 27.11.2026: takich scen nie importujemy, a obecne chowamy (zrodla dostaja
# dead_reason REASON_MINORS, app/scheduler/minor_scenes.py). Dokladne slugi, nie szukanie
# podciagu: "Loli Pop" to pseudonim doroslej performerki, "bear and cub" i "cub" to slang
# gejowski, "child" pada w tytulach o ciazy. Same "lolicon"/"shotacon" sa jednoznaczne
# takze wewnatrz dluzszego sluga. Komiksy maja wlasna, szersza liste (app/comics/resolver.py).
MINOR_TAG_SLUGS = frozenset({
    "loli", "lolis", "lolicon", "oppai-loli", "shota", "shotas", "shotacon",
    "toddlercon", "underage", "preteen",
})
MINOR_TAG_PART_SQL = r"(^|-)(lolicon|shotacon)(-|$)"
_MINOR_TAG_PART_RE = re.compile(MINOR_TAG_PART_SQL)
REASON_MINORS = "minor-content"


def is_minor_tag(slug: str | None) -> bool:
    return bool(slug) and (slug in MINOR_TAG_SLUGS or bool(_MINOR_TAG_PART_RE.search(slug)))
