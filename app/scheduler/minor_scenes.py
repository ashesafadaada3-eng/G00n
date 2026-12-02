"""Chowanie scen z tagami oznaczajacymi seks z udzialem dzieci (decyzja Jana 27.11.2026).

Import ich nie wpuszcza (`app/ingest.py`, `is_minor_tag`), ale tag moze dojsc pozniej z innego
zrodla, a do schowanej sceny dedup moze doczepic nowe zrodlo z innego tuba. Dlatego zadanie co
godzine oznacza zywe zrodla takich scen jako martwe. Scena bez zywych zrodel znika z list,
wyszukiwania i stron SEO.

Tag lolicon daje tylko hentaiplay. Te same serie (czesto te same odcinki) sa na hentaimama i
xanimeporn bez tego tagu, wiec drugi krok chowa na stronach z animacja wszystkie odcinki serii,
ktorej jakikolwiek odcinek ma taki tag (klucz serii: `_SERIES_STRIP`).

Cofniecie: dead_at i dead_reason na NULL tam, gdzie dead_reason = REASON_MINORS (tag) albo
REASON_MINORS_SERIES (seria).

Pierwszy przebieg 27.11.2026: 359 zrodel po tagu (w tym 344 odcinki z hentaiplay z tagiem
lolicon) i ok. 730 scen po serii (hentaimama, xanimeporn, hentaigasm, reszta hentaiplay).
"""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.resolve.gates import MINOR_TAG_PART_SQL, MINOR_TAG_SLUGS, REASON_MINORS
from app.verticals import ANIMATION_ORIGINS

REASON_MINORS_SERIES = REASON_MINORS + "-series"

# Seria = tytul bez numeru odcinka i dopiskow stron: "Episode 2 English" (hentaiplay),
# "Episode 2 [Sub-ENG]" (xanimeporn, hentaimama), "The Animation 2 Subbed" (hentaigasm), bez
# interpunkcji. Kontynuacje ("Hatsu Inu 2") wpadaja do serii bazowej. Klucz krotszy niz 4 znaki
# pomijamy, zeby nie lapac przypadkowych tytulow.
_SERIES_STRIP = (
    r"(\s+(episode|ep\.?)\s*\d+.*|\s+\d+(\s.*)?"
    r"|\s+(season|subbed|raw|english|dubbed|preview|uncensored|the animation)(\s.*)?|\s*[\[(].*)$"
)


def _series(col: str) -> str:
    return f"trim(regexp_replace(regexp_replace(lower({col}), :strip, ''), '[^a-z0-9]+', ' ', 'g'))"


_MINOR_SCENES_SQL = """
    SELECT st.scene_id FROM scene_tags st JOIN tags t ON t.id = st.tag_id
    WHERE t.slug = ANY(:slugs) OR t.slug ~ :part"""


def hide_minor_scenes(session: Session) -> int:
    """Zwraca liczbe zrodel oznaczonych w tym przebiegu (po tagu i po serii)."""
    params = {"slugs": sorted(MINOR_TAG_SLUGS), "part": MINOR_TAG_PART_SQL}
    by_tag = session.execute(
        text(
            f"""
            UPDATE playback_sources SET dead_at = now(), dead_reason = :r
            WHERE dead_at IS NULL AND scene_id IN ({_MINOR_SCENES_SQL})"""
        ),
        {**params, "r": REASON_MINORS},
    ).rowcount or 0
    by_series = session.execute(
        text(
            f"""
            WITH bad AS (
                SELECT series FROM (
                    SELECT DISTINCT {_series("s.title")} AS series FROM scenes s
                    WHERE s.id IN ({_MINOR_SCENES_SQL})
                ) x WHERE length(series) >= 4
            ), hit AS (
                SELECT DISTINCT p.scene_id FROM playback_sources p JOIN scenes s ON s.id = p.scene_id
                WHERE p.dead_at IS NULL AND p.origin = ANY(:anim)
                  AND {_series("s.title")} IN (SELECT series FROM bad)
            )
            UPDATE playback_sources SET dead_at = now(), dead_reason = :r
            WHERE dead_at IS NULL AND scene_id IN (SELECT scene_id FROM hit)"""
        ),
        {**params, "r": REASON_MINORS_SERIES, "strip": _SERIES_STRIP, "anim": list(ANIMATION_ORIGINS)},
    ).rowcount or 0
    return by_tag + by_series
