"""porntrex.com, latest-vids BROWSE scraper (KVS), obok istniejącego search scrapera.

PornTrexScraper (search, performer-driven) zostaje w ALL_DIRECT_SCRAPERS, daje
pokrycie back-catalogu performerów. Ten browse dokłada gwarancję świeżości wprost
z feedu `/latest-updates/<n>/` (próg watchdog 48h zamiast 168h, nie zależy od kolejki
performerów). Wzorzec jak xvideos (search + browse równolegle).

KVS listing tile:
  <div ... data-item-id="<id>"><a href="https://www.porntrex.com/video/<id>/<slug>">
    <img data-src="//ptx.cdntrex.com/contents/.../300x168/1.jpg" alt="<Tytuł>">
    <div class="duration">MM:SS</div>
Playback: KVS, natywny extractor `porntrexcom` (token expires+md5, portable), bez zmian.
"""
from __future__ import annotations

import html
import logging
import re

from app.connectors.base import RawPlaybackSource, RawScene
from app.connectors.direct_scrapers._browse_base import (
    BaseBrowseScraper,
    ListingUnavailable,
    clock_seconds,
    phash_fingerprints,
)
from app.connectors.direct_scrapers.porntrex import canonical_url
from app.extractors._fetch import page_get

log = logging.getLogger(__name__)

_BASE = "https://www.porntrex.com"
_A_RE = re.compile(
    r'<a\s+href="(?P<url>https?://(?:www\.)?porntrex\.com/video/\d+/[^"]*)"', re.IGNORECASE
)
_ALT_RE = re.compile(r'alt="([^"]*)"')
_THUMB_RE = re.compile(r'data-src="(//[^"]+\.(?:jpg|jpeg|webp|png)[^"]*)"', re.IGNORECASE)
# porntrex zmienił markup kafelka (audit 2026-07-26): `class="duration">MM:SS<` →
# `<div class="durations"><i class="fa fa-clock-o"></i> MM:SS</div>`. Stary wzorzec
# przestał matchować → duration_sec=NULL dla ~95% świeżych scen, a mobile domyślnie
# filtruje `min_duration_sec=60`, więc te sceny BYŁY NIEWIDOCZNE w apce (6479 scen w
# 7 dni; user: "nie widzę nowych scen z porntrex"). Wzorzec obsługuje oba warianty:
# liczbę mnogą, opcjonalną ikonę <i> przed wartością i H:MM:SS.
_DUR_RE = re.compile(
    r'class="durations?"[^>]*>(?:\s*<i[^>]*>\s*</i>)?\s*([\d]{1,2}(?:\s*:\s*[\d]{2}){1,2})'
)


class PornTrexBrowseScraper(BaseBrowseScraper):
    sitetag = "porntrexcom"

    def _listing_url(self, page: int) -> str:
        return f"{_BASE}/latest-updates/{page}/"

    def crawl_page(self, page: int) -> list[RawScene] | None:
        url = self._listing_url(page)
        try:
            res = page_get(url, timeout=self._timeout)
        except Exception as e:
            raise ListingUnavailable(f"porntrex strona {page}: {type(e).__name__}: {e}") from e
        # Zablokowany listing nie ma kafelkow, a [] to dla deep-crawla koniec katalogu.
        text = self._listing_text(res, page)
        if text is None:
            return self._no_scene_links(page)

        out: list[RawScene] = []
        seen: set[str] = set()
        anchors = list(_A_RE.finditer(text))
        for idx, m in enumerate(anchors):
            scene_url = canonical_url(m.group("url"))
            if scene_url in seen:
                continue
            seen.add(scene_url)
            win = text[m.start(): (anchors[idx + 1].start() if idx + 1 < len(anchors) else m.end() + 700)]

            am = _ALT_RE.search(win)
            title = html.unescape(am.group(1)).strip() if am else ""
            if not title:
                # fallback: slug → tytuł
                sl = re.search(r"/video/\d+/([a-z0-9\-]+)", scene_url)
                title = sl.group(1).replace("-", " ").strip().title() if sl else ""
            if not title:
                continue
            tm = _THUMB_RE.search(win)
            thumb = ("https:" + tm.group(1)) if tm else None
            dm = _DUR_RE.search(win)
            duration_sec = clock_seconds(dm.group(1) if dm else None)
            fingerprints = phash_fingerprints(thumb, referer=_BASE + "/")

            out.append(
                RawScene(
                    external_id=f"{self.sitetag}:{scene_url}",
                    title=title,
                    duration_sec=duration_sec,
                    url=scene_url,
                    performers=[],
                    tags=[],
                    fingerprints=fingerprints,
                    playback_sources=[
                        RawPlaybackSource(
                            origin=f"tube:{self.sitetag}",
                            page_url=scene_url,
                            duration_sec=duration_sec,
                            thumbnail_url=thumb,
                        )
                    ],
                )
            )
        if not anchors:
            return self._no_scene_links(page)
        log.info("porntrex browse page %d: %d scenes", page, len(out))
        return self._page_scenes(page, len(anchors), out, 0)
