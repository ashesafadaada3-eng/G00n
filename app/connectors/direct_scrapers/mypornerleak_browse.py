"""mypornerleak.com, latest BROWSE scraper via WordPress REST API, obok search scrapera.

MyPornerLeakScraper (search) zostaje w ALL_DIRECT_SCRAPERS; ten browse dokłada
świeżość wprost z WP REST (`/wp-json/wp/v2/posts?_embed=1`). W odróżnieniu od
perverzija/porndish, mypornerleak WYSTAWIA custom taksonomię `actors` w REST →
mamy też performerów (nie tylko studio z `category` + tagi z `post_tag`).

Playback: post page embeduje hoster iframe → extractor `mypornerleakcom` →
`_embed_iframe`, resolwowany phone-side (bez zmian).
"""
from __future__ import annotations

import logging

from app.connectors.direct_scrapers._wp_rest import BaseWpRestScraper
from app.extractors._fetch import page_get
from app.extractors.thumb_extract import extract_thumbnail_url

log = logging.getLogger(__name__)


class MyPornerLeakBrowseScraper(BaseWpRestScraper):
    sitetag = "mypornerleakcom"
    base_url = "https://mypornerleak.com"
    performer_taxonomy = "actors"

    def _fallback_thumb(self, link: str) -> str | None:
        # Od 2026-09 REST nie ma featured media (featured_media=0, brak img w tresci);
        # strona posta ma og:image (zgloszenie 94e1da85).
        try:
            pr = page_get(link, timeout=15.0)
            if pr.status_code == 200:
                return extract_thumbnail_url(pr.text)
        except Exception as e:  # noqa: BLE001
            log.debug("mypornerleak og:image fetch failed for %s: %s", link, e)
        return None
