"""perverzija.com, latest browse scraper via WordPress REST API.

Historia: dawniej search scraper (`?s=`), ale 2026-06 perverzija rate-limituje search
(429) a homepage jest JS-renderowane (brak linków postów w surowym HTML) → search
zwracał 0. To WordPress, więc czysty kanał to REST API: `/wp-json/wp/v2/posts` daje
ustrukturyzowany JSON (link, date, title, featured thumb, taksonomie) jednym requestem
na stronę. VPS dociera (curl_cffi bypassuje JA3; 200 nie 403). Przerobione na browse
2026-06-22 (user request).

Z REST `?_embed=1` bierzemy: tytuł, datę, miniaturę (featured_media), STUDIO
(taksonomia `category`, np. "DadCrush"/"TeamSkeet", to studyjny re-up) i tagi
(`post_tag`). Performerów REST nie wystawia (custom taksonomia `stars` bez show_in_rest)
→ puste, dorabia canonical-merge (content studyjny dobrze matchuje TPDB/StashDB; tytuł
i tak ma nazwiska).

Playback: post page (tube.perverzija.com/<slug>/) embeduje xtremestream iframe →
extractor `perverzijacom` → `_embed_iframe` → hoster resolwowany phone-side.
"""
from __future__ import annotations

from app.connectors.base import RawStudio
from app.connectors.direct_scrapers._wp_rest import BaseWpRestScraper, dashed_title_cast
from app.extractors._fetch import FetchResult
from app.extractors.tubes.perverzija import fetch_perverzija


class PerverzijaScraper(BaseWpRestScraper):
    sitetag = "perverzijacom"
    base_url = "https://www.perverzija.com"

    def _get(self, url: str) -> FetchResult:
        return fetch_perverzija(url, timeout=self._timeout)

    def _title_performers(self, title: str, studio: RawStudio | None) -> list[str]:
        """Tytul perverzija to zwykle „Studio, Obsada, Tytul" (czlony rozdziela polpauza).

        REST nie podaje obsady (taksonomia `stars` bez show_in_rest), a sceny dostawaly ja
        tylko po sklejeniu z TPDB/StashDB. Od ok. 16.10 sklejan bylo malo (watchdog GOON-8Y:
        0,02 osoby na scene, wczesniej 0,81) i np. „PornWorld, Lucy Li, Anal Afternoons"
        zostala bez nikogo (zgloszenie 36d8e40d).
        """
        return dashed_title_cast(title, studio.name if studio else None)
