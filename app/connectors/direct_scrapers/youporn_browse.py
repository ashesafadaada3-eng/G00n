"""youporn.com, latest BROWSE scraper (JSON-LD + page-parse), obok search scrapera.

YouPornScraper (search) zostaje w ALL_DIRECT_SCRAPERS; ten browse dokłada świeżość
wprost z `/browse/time/?page=<n>` (newest-first, SSR). Detail page ma JSON-LD
VideoObject (name/duration/uploadDate/thumbnail), i TYLKO to bierzemy.

UWAGA: performerów/tagów z detail-strony NIE wyciągamy. JSON-LD nie ma pola `actor`,
a linki `/pornstar/` i `/category/` na stronie są zaśmiecone sidebarem (popularne
pornstars/related) bez czystego scene-scoped kontenera, naiwny regex podpinał te
same 2 pornstars do KAŻDEJ sceny (mass-misattribution). Browse to tylko sygnał
świeżości (próg watchdog 48h); performerów/tagi dorabia canonical-merge + istniejący
search scraper (performer-driven). Listing SSR (/watch/<id>/); homepage JS-renderowany.
"""
from __future__ import annotations

import logging
import re

from app.connectors.base import RawPlaybackSource, RawScene
from app.connectors.direct_scrapers._browse_base import BaseBrowseScraper, meta_content
from app.connectors.direct_scrapers.youporn import canonical_path
from app.normalize.jsonld import iso_date, iso_duration, video_object

log = logging.getLogger(__name__)

_BASE = "https://www.youporn.com"
_SCENE_URL_RE = re.compile(r'href="(/watch/\d+[^"]*)"', re.IGNORECASE)
class YouPornBrowseScraper(BaseBrowseScraper):
    sitetag = "youporncom"

    def _listing_url(self, page: int) -> str:
        return f"{_BASE}/browse/time/?page={page}"

    def _extract_scene_urls(self, listing_html: str) -> list[str]:
        return list(dict.fromkeys(
            f"{_BASE}{canonical_path(p)}" for p in _SCENE_URL_RE.findall(listing_html)
        ))

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        video = video_object(detail_html) or {}
        title = (video.get("name") or "").strip() or (meta_content(detail_html, property="og:title") or "").strip()
        if not title:
            return None

        duration_sec = iso_duration(video.get("duration"))
        release_date = iso_date(video.get("uploadDate") or video.get("datePublished"))
        thumbnail_url = video.get("thumbnailUrl") or meta_content(detail_html, property="og:image")
        if isinstance(thumbnail_url, list):
            thumbnail_url = thumbnail_url[0] if thumbnail_url else None

        # performers/tags celowo puste, patrz docstring (sidebar pollution, brak
        # scene-scoped kontenera). Dorabia canonical-merge + search scraper.
        return RawScene(
            external_id=f"{self.sitetag}:{scene_url}",
            title=title,
            duration_sec=duration_sec,
            release_date=release_date,
            url=scene_url,
            performers=[],
            tags=[],
            playback_sources=[
                RawPlaybackSource(
                    origin=f"tube:{self.sitetag}",
                    page_url=scene_url,
                    duration_sec=duration_sec,
                    thumbnail_url=thumbnail_url,
                )
            ],
            raw={"source": "youporn_browse"},
        )
