"""xnxx.com, BROWSE scraper (JSON-LD), obok search scrapera.

Detail page ma JSON-LD VideoObject (name/duration/uploadDate/thumbnail), i TYLKO to
bierzemy. Mimo wspólnego silnika z xvideos, xnxx detail NIE wystawia w SSR linków
`/models/` ani `/tags/` (0 wystąpień, ładowane JS-em) → performerów/tagi dorabia
canonical-merge + istniejący performer-search. XnxxScraper (search) zostaje; browse
dokłada sygnał świeżości. Tytuł z JSON-LD bywa HTML-encoded (`&comma;`/`&excl;`) →
html.unescape.

Listing: xnxx NIE ma czystego SSR `/new/` (404), ale `/best/<YYYY-MM>/<page>` jest
SSR (linki /video-<id>/ w surowym HTML). Bierzemy bieżący miesiąc, pokrywa świeży
content (sortowanie best-of-month, nie ściśle chronologiczne, ale dla sygnału
świeżości wystarcza; ścisłą chronologię i tak daje performer-search). Homepage
xnxx jest JS-renderowany (0 linków w surowym HTML), stąd /best/.

Ranking miesiaca pojawia sie z opoznieniem: 2026-11-02 `/best/2026-11/1` dawal 500, a
`/best` przekierowywal az na 2026-09. Miesiac wybieramy raz na instancje po STATUSIE
strony 1 biezacego (500/404 albo przekierowanie gdzie indziej = poprzedni miesiac) i
trzymamy go dla kazdej strony. Wczesniejszy wybor po pustej stronie 1 nie dzialal w
deep-crawlu (kursor > 1 trafial w nieistniejace `/best/<biezacy>/N`, czyli "koniec
katalogu"), a blad parsera strony 1 po cichu zmienial miesiac (przeglad kodu 2.11.2026).

Playback bez zmian (extractor `xnxxcom`). Phash pominięty (xnxx crop-thumbnaile,
0% hit do canonical, jak xvideos).
"""
from __future__ import annotations

import html
import logging
import re
from datetime import date, timedelta

from app.connectors.base import RawPlaybackSource, RawScene
from app.connectors.direct_scrapers._browse_base import (
    BaseBrowseScraper,
    ListingUnavailable,
    meta_content,
)
from app.extractors._fetch import page_get
from app.normalize.jsonld import iso_date, iso_duration, video_object

log = logging.getLogger(__name__)

_BASE = "https://www.xnxx.com"
_SCENE_URL_RE = re.compile(r'href="(/video-[a-z0-9]+/[a-z0-9_\-]+)"', re.IGNORECASE)
_SETTITLE_RE = re.compile(r"html5player\.setVideoTitle\('([^']+)'\)")
class XnxxBrowseScraper(BaseBrowseScraper):
    sitetag = "xnxxcom"
    # Miesiac rankingu ustalony przy pierwszej stronie tej instancji (patrz docstring).
    _month: date | None = None

    def _ranking_month(self) -> date:
        if self._month is not None:
            return self._month
        cur = date.today().replace(day=1)
        url = f"{_BASE}/best/{cur:%Y-%m}/1"
        try:
            res = page_get(url, timeout=self._timeout, proxy=self._proxy)
        except Exception as e:
            raise ListingUnavailable(f"xnxx: ranking {cur:%Y-%m}: {type(e).__name__}: {e}") from e
        if 200 <= res.status_code < 300 and f"/best/{cur:%Y-%m}" in res.url:
            self._month = cur
        elif res.status_code in (404, 500) or 200 <= res.status_code < 400:
            # 500/404 albo przekierowanie na inny miesiac: rankingu jeszcze nie ma.
            self._month = (cur - timedelta(days=1)).replace(day=1)
            log.info("xnxx: ranking %s HTTP %s, biore %s", f"{cur:%Y-%m}", res.status_code,
                     f"{self._month:%Y-%m}")
        else:
            # 403/429/502/503: blokada albo chwilowa awaria, nie wiadomo, ktory miesiac.
            raise ListingUnavailable(f"xnxx: ranking {cur:%Y-%m}: HTTP {res.status_code}")
        return self._month

    def _listing_url(self, page: int) -> str:
        return f"{_BASE}/best/{self._ranking_month():%Y-%m}/{page}"

    def _extract_scene_urls(self, listing_html: str) -> list[str]:
        return [_BASE + p for p in dict.fromkeys(_SCENE_URL_RE.findall(listing_html))]

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        video = video_object(detail_html) or {}
        title = (video.get("name") or "").strip()
        if not title:
            m = _SETTITLE_RE.search(detail_html)
            title = m.group(1).strip() if m else (meta_content(detail_html, property="og:title") or "").strip()
        title = html.unescape(title).strip()
        if not title:
            return None

        duration_sec = iso_duration(video.get("duration"))
        release_date = iso_date(video.get("uploadDate") or video.get("datePublished"))
        thumbnail_url = video.get("thumbnailUrl") or meta_content(detail_html, property="og:image")
        if isinstance(thumbnail_url, list):
            thumbnail_url = thumbnail_url[0] if thumbnail_url else None

        # performers/tags puste, xnxx detail nie ma ich w SSR (patrz docstring).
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
            raw={"source": "xnxx_browse"},
        )
