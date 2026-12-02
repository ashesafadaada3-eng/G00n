"""porndish.com, latest browse scraper via WordPress REST API.

Historia: dawniej search scraper (`?s=`), zamarzł 2026-05-07 (search przestał dawać
nowe sceny, 1151h cisza, watchdog GOON-16). To WordPress (g1/bimber theme), VPS
dociera, więc czysty kanał to REST API: `/wp-json/wp/v2/posts?_embed=1` daje
ustrukturyzowany JSON jednym requestem na stronę. Przerobione na browse 2026-06-24
(ten sam wzorzec co perverzija).

Z REST `_embed`: tytuł, data, miniatura (featured_media), STUDIO (taksonomia
`category`, np. "Freeuse Fantasy", content studyjny) i tagi (`post_tag`, porndish
miesza w nich performerów z gatunkami, bierzemy jak jest; canonical-merge i tak
dorabia performerów z TPDB/StashDB, a tytuł ma nazwiska). Obsadę bierzemy z
tytułu (post_tag nie oddziela jej od gatunków), patrz `_title_performers`.

Playback: post page embeduje hoster iframe → extractor `porndishcom` → `_embed_iframe`
→ resolwowany phone-side.
"""
from __future__ import annotations

import re

from app.connectors.base import RawStudio
from app.connectors.direct_scrapers._wp_rest import BaseWpRestScraper, cast_names, dashed_title_cast

# Obsada w tytule: „[Studio] Obsada (Tytul)", „[Studio] Obsada" i polpauza przed tytulem
# albo „Studio RR MM DD Obsada" i polpauza. Za obsada musi cos stac, inaczej „[Studio] Sam
# Tytul" dalby tytul jako nazwisko.
_BRACKET_CAST_RE = re.compile(r"^\[[^\]]+\]\s*(.+?)(?:\s\(|\s[\u2013\u2014-]\s)")
_DATED_CAST_RE = re.compile(r"^\S+ \d\d \d\d \d\d (.+?)\s[\u2013\u2014-]\s")


class PornDishScraper(BaseWpRestScraper):
    sitetag = "porndishcom"
    base_url = "https://www.porndish.com"

    def _title_performers(self, title: str, studio: RawStudio | None) -> list[str]:
        """Bez tego obsade dawalo dopiero sklejenie z TPDB/StashDB, czyli po kilku godzinach
        albo wcale; watchdog GOON-8R widzial 0 osob na swiezych scenach."""
        if m := _BRACKET_CAST_RE.match(title) or _DATED_CAST_RE.match(title):
            return cast_names(m.group(1))
        return dashed_title_cast(title, studio.name if studio else None)
