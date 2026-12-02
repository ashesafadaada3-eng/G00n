"""fpo.xxx, latest-vids browse scraper (KVS engine).

Historia: dawniej WordPress-search scraper (`?s=`), ale fpo.xxx to KVS, nie WP,
search zwracał 0 (regex slug-URL nie pasował do `/video/<id>/`). Przerobione na
BROWSE (latest z `/new-<n>/`), 2026-06-22 (user request: ożywić zamrożone tuby).

Listing tile (`/new-<n>/`):
  <a href="https://www.fpo.xxx/video/<id>/<slug>/" title="<Tytuł>">
    <img data-original="...screenshots/.../320x180/1.jpg">          → thumb
    <span class="duration">1:59:10</span>                           → duration
→ tytuł, miniatura, duration, URL sceny. Performerów/tagów listing nie ma czysto
  (tytuł bywa JAV-code "Imai Kaho-RKI-602 ..."), więc puste → dorabia canonical-merge.

Playback: KVS (kt_player + license_code na detail page), token IP-bound, resolve
PO STRONIE TELEFONU (fpoxxxResolver.ts / WebView fallback, extractor `fpoxxx`).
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
from app.extractors._fetch import page_get

log = logging.getLogger(__name__)

_BASE = "https://www.fpo.xxx"
# Kafelek: <a href="...fpo.xxx/video/<id>/<slug>/" title="<tytuł>">. Reszta pól w oknie.
_A_RE = re.compile(
    r'<a\s+href="(?P<url>https?://(?:www\.)?fpo\.xxx/video/\d+/[^"]*)"\s+title="(?P<title>[^"]*)"',
    re.IGNORECASE,
)
_THUMB_RE = re.compile(r'data-original="([^"]+)"', re.IGNORECASE)
_DUR_RE = re.compile(r'class="duration">\s*([\d]{1,2}(?:\s*:\s*[\d]{2}){1,2})\s*<')


class FpoxxxScraper(BaseBrowseScraper):
    sitetag = "fpoxxx"

    def _listing_url(self, page: int) -> str:
        return f"{_BASE}/new-{page}/"

    def crawl_page(self, page: int) -> list[RawScene] | None:
        url = self._listing_url(page)
        try:
            res = page_get(url, timeout=self._timeout)
        except Exception as e:
            raise ListingUnavailable(f"fpoxxx strona {page}: {type(e).__name__}: {e}") from e
        # Status i strona wyzwania: zablokowany listing nie ma kafelkow, a [] to dla
        # deep-crawla koniec katalogu (przeglad kodu 2.11.2026).
        text = self._listing_text(res, page)
        if text is None:
            return self._no_scene_links(page)

        out: list[RawScene] = []
        seen: set[str] = set()
        anchors = list(_A_RE.finditer(text))
        for idx, m in enumerate(anchors):
            scene_url = m.group("url").replace("://www.", "://").rstrip("/") + "/"
            if scene_url in seen:
                continue
            seen.add(scene_url)
            title = html.unescape(m.group("title") or "").strip()
            if not title:
                continue
            win_end = anchors[idx + 1].start() if idx + 1 < len(anchors) else m.end() + 900
            window = text[m.start():win_end]

            tm = _THUMB_RE.search(window)
            thumb = tm.group(1) if tm else None
            dm = _DUR_RE.search(window)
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
        log.info("fpoxxx browse page %d: %d scenes", page, len(out))
        return self._page_scenes(page, len(anchors), out, 0)
