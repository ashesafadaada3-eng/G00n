"""porndoe.com, latest-vids browse scraper.

Dołączony 2026-05-21 (theporndude audit). Jedyny verified high-value candidate
z 172 tube'ów na theporndude.com/top-porn-tube-sites + /full-porn-movies-sites.

Czemu wart: każda scena ma kompletny **JSON-LD VideoObject** schema:
  - name (title), description, uploadDate (ISO timestamp), duration (ISO 8601)
  - producer + publisher → named studio z `/channel-profile/<slug>` URL
  - actor[] → named performers z `/pornstars-profile/<slug>` URL
  - thumbnailUrl (CDN p.cdnc.porndoe.com)

To wystarczy do composite fuzzy match w resolverze (studio + performer Jaccard +
date proximity + title token-set + duration). Phash hit-rate niski (porndoe robi
własne crop-thumbnaile 390x219, nie hot-linkuje studio art), ale rich metadata
nadrabia, jak pornxp/porn00.

URL patterns:
  - Listing: `sitemap_videos.xml` (patrz `_load_catalog`, HTML listingu to atrapa)
  - Scene:   `/watch/<id>` gdzie id = `pd` + 10 alfanum (stable)
  - Studio:  `/channel-profile/<slug>`
  - Performer: `/pornstars-profile/<slug>`
  - Tags/categories: `/categories/<slug>`

Playback: stream URL NIE jest inline w SSR HTML, player JS init dopiero po user
"Play" click. Dajemy playback_source z page_url + origin `tube:porndoecom`;
extractor w `_REGISTRY` mapuje na `_vps_blocked_fallback.extract` → mobile WebView
INJECTED_JS scrapuje `<video>.src` po phone IP (0 VPS bandwidth, zgodne z
pre-public bandwidth/anonimowość priorytet).
"""
from __future__ import annotations

import logging
import re

from app.config import get_settings
from app.extractors._fetch import page_get
from app.connectors.base import (
    RawPerformer,
    RawPlaybackSource,
    RawScene,
    RawStudio,
    RawTag,
)
from app.connectors.direct_scrapers._browse_base import BaseBrowseScraper, phash_fingerprints
from app.normalize.jsonld import iso_date, iso_duration, video_object

log = logging.getLogger(__name__)

_BASE = "https://porndoe.com"

# Listing z sitemapy wideo (patrz crawl_page): blok <url>, jego <loc> i data publikacji.
_SITEMAP_URL_BLOCK_RE = re.compile(r"<url>(.*?)</url>", re.DOTALL | re.IGNORECASE)
_SITEMAP_LOC_RE = re.compile(r"<loc>\s*([^<]+?)\s*</loc>", re.IGNORECASE)
_SITEMAP_PUBDATE_RE = re.compile(
    r"<video:publication_date>\s*([^<]+?)\s*</video:publication_date>", re.IGNORECASE
)
_SITEMAP_PAGE_SIZE = 31
_WATCH_ID_RE = re.compile(r"/watch/([a-z0-9]+)", re.IGNORECASE)
# Porndoe to oficjalne kanaly studiow ze skrotami scen (sprawdzone 2026-10-31): mediana
# Brazzers 32 min w kanonie i 10,7 na porndoe, Reality Kings 35/10,7, Japan HDV 34/5,3.
# Krotszych nie bierzemy; dawne zrodla oznaczone jako martwe (dead_reason porndoe-skrot).
_MIN_DURATION_SEC = 660

# Tagi/kategorie z DOM (JSON-LD genre bywa pusty). porndoe URL: `/category/<id>/<slug>`.
_TAG_LINK_RE = re.compile(
    r'href="/category/\d+/([a-z0-9\-]+)"[^>]*>([^<]+)</a>', re.IGNORECASE
)

def _slug_from_url(url: str | None) -> str | None:
    """`https://porndoe.com/channel-profile/fantasy-girl-pass` → `fantasy-girl-pass`."""
    if not url:
        return None
    m = re.search(r"/(?:channel-profile|pornstars-profile)/([a-z0-9\-]+)", url, re.IGNORECASE)
    return m.group(1) if m else None


class PornDoeScraper(BaseBrowseScraper):
    sitetag = "porndoecom"

    def __init__(self) -> None:
        super().__init__()
        # Bright Data ISP proxy, bo porndoe zaczal oddawac 403 na IP serwerowni.
        # Objawialo sie to jako "tub sie wyczerpal", a nie jako blad: ostatnia nowa
        # scena wpadla 2026-08-21, watchdog krzyczal 173 h, a scraper po cichu dostawal
        # 403 i zero linkow. Sprawdzone 2026-08-31: bez proxy 403 i 0 scen, przez proxy
        # 200 i 31 scen z pierwszej strony.
        self._proxy = get_settings().brightdata_proxy_url
        if not self._proxy:
            log.warning("porndoe: BRIGHTDATA_PROXY_URL nieustawione, scraper wylaczony")
        self._catalog: list[str] | None = None

    # 2026-10-13: porndoe to aplikacja Angular. HTML `/videos/most-recent` (i `?page=N`,
    # `/videos/newest`, nawet z naglowkiem XHR) to statyczna atrapa z tymi samymi 31
    # scenami z 11.09, prawdziwa lista laduje sie skryptem. Browse mial przez to new=0
    # od 11.09 (watchdog 755 h). Zrodlem listingu jest `sitemap_videos.xml`: plaski urlset
    # z 1000 najnowszych /watch/ i `<video:publication_date>`, w probie 13.10 wszystkie
    # 1000 nieznane w bazie. Katalog ladowany raz na instancje, stronicowany po
    # _SITEMAP_PAGE_SIZE, szczegoly jak dotad z JSON-LD strony sceny (przez proxy).
    def _load_catalog(self) -> list[str] | None:
        if self._catalog is not None:
            return self._catalog
        try:
            res = page_get(f"{_BASE}/sitemap_videos.xml", timeout=90, proxy=self._proxy)
            res.raise_for_status()
        except Exception as e:
            log.warning("porndoe: sitemap_videos fetch failed: %s", e)
            return None
        entries: list[tuple[str, str]] = []
        for block in _SITEMAP_URL_BLOCK_RE.findall(res.text):
            loc = _SITEMAP_LOC_RE.search(block)
            if not loc or "/watch/" not in loc.group(1):
                continue
            pub = _SITEMAP_PUBDATE_RE.search(block)
            entries.append((pub.group(1) if pub else "", loc.group(1).strip()))
        if not entries:
            log.warning("porndoe: sitemap_videos bez wpisow /watch/")
            return None
        entries.sort(key=lambda e: e[0], reverse=True)
        catalog = list(dict.fromkeys(url for _, url in entries))
        log.info("porndoe: katalog z sitemapy, %d scen", len(catalog))
        self._catalog = catalog
        return catalog

    def crawl_page(self, page: int):
        # Bez proxy nie ma po co uderzac (gwarantowane 403). Pusta lista = "wyczerpany",
        # dzieki czemu deep-crawl nie ponawia w kolko.
        if not self._proxy:
            return []
        catalog = self._load_catalog()
        if catalog is None:
            return None
        chunk = catalog[(page - 1) * _SITEMAP_PAGE_SIZE: page * _SITEMAP_PAGE_SIZE]
        if not chunk:
            return []
        out = []
        short = 0
        for scene_url in chunk:
            try:
                res = page_get(scene_url, timeout=self._timeout, proxy=self._proxy)
                detail_html = res.text
            except Exception as e:
                log.info("porndoe detail fetch failed %s: %s", scene_url, e)
                continue
            try:
                raw = self._parse_detail(scene_url, detail_html)
            except Exception as e:
                log.warning("porndoe detail parse failed %s: %s", scene_url, e)
                continue
            if raw is not None and raw.duration_sec is not None and raw.duration_sec < _MIN_DURATION_SEC:
                short += 1
                continue
            if raw is not None:
                out.append(raw)
        if short:
            log.info("porndoe: %d skrotow (< %d s) pominietych na stronie %d", short, _MIN_DURATION_SEC, page)
            # Celowe: pusta strona 1 po samych skrotach to nie awaria listingu (3.11.2026).
            self.skipped += short
        if not out and not short:
            # Wszystkie strony z tej paczki bez VideoObject. Sprawdzone 2026-10-13: dla IP
            # proxy (Bright Data ISP, wyjscie w Londynie) kazdy nowy /watch/ przekierowuje
            # na /videos, a listing stoi na 11.09, takze na de./fr./br. subdomenach; stare
            # sceny (sprzed wrzesnia) otwieraja sie normalnie. Wyglada na ograniczenie
            # katalogu dla Wielkiej Brytanii (Online Safety Act), nie na blad parsera.
            # None = "przejsciowo nie da sie", zeby deep-crawl nie oznaczyl zrodla jako
            # wyczerpanego. Fix wymaga wyjscia proxy spoza UK.
            log.warning("porndoe: 0 z %d stron sceny sparsowanych (geo-blokada UK?)", len(chunk))
            return None
        return out

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        video = video_object(detail_html)
        if not video:
            log.info("porndoe: no JSON-LD VideoObject on %s", scene_url)
            return None

        title = (video.get("name") or "").strip()
        if not title:
            return None

        watch_id_m = _WATCH_ID_RE.search(scene_url)
        watch_id = watch_id_m.group(1) if watch_id_m else None

        description = (video.get("description") or "").strip() or None
        duration_sec = iso_duration(video.get("duration"))
        release_date = iso_date(
            video.get("uploadDate") or video.get("datePublished")
        )
        thumbnail_url = video.get("thumbnailUrl") or None

        # Studio: producer / publisher (Organization). Preferuj producer.
        studio: RawStudio | None = None
        for key in ("producer", "publisher"):
            org = video.get(key)
            if isinstance(org, dict) and org.get("name"):
                name = org["name"].strip()
                slug = _slug_from_url(org.get("url")) or re.sub(
                    r"[^a-z0-9]+", "-", name.lower()
                ).strip("-")
                if name:
                    studio = RawStudio(
                        external_id=f"{self.sitetag}:channel:{slug}",
                        name=name,
                        slug=slug,
                    )
                    break

        # Performers: actor[] (lista Person lub pojedynczy Person).
        performers: list[RawPerformer] = []
        seen_perf: set[str] = set()
        actors = video.get("actor")
        if isinstance(actors, dict):
            actors = [actors]
        if isinstance(actors, list):
            for actor in actors:
                if not isinstance(actor, dict):
                    continue
                name = (actor.get("name") or "").strip()
                if not name:
                    continue
                slug = _slug_from_url(actor.get("url")) or re.sub(
                    r"[^a-z0-9]+", "-", name.lower()
                ).strip("-")
                if slug in seen_perf:
                    continue
                seen_perf.add(slug)
                performers.append(
                    RawPerformer(
                        external_id=f"{self.sitetag}:performer:{slug}",
                        name=name,
                    )
                )

        # Tagi: z DOM (`/categories/<slug>` / `/tags/<slug>`).
        tags: list[RawTag] = []
        seen_tag: set[str] = set()
        for m in _TAG_LINK_RE.finditer(detail_html):
            slug, name = m.group(1), m.group(2).strip()
            if not name or name.lower() in ("categories", "tags", ""):
                continue
            if slug in seen_tag or len(slug) > 60:
                continue
            seen_tag.add(slug)
            tags.append(
                RawTag(external_id=f"{self.sitetag}:tag:{slug}", name=name, slug=slug)
            )

        # Phash z thumbnail (porndoe robi własne crop-thumbnaile, niski hit-rate
        # oczekiwany, ale graceful: brak match → resolver spada do composite scoring).
        fingerprints = phash_fingerprints(thumbnail_url, referer=_BASE + "/")

        # Playback, page_url do scena strony. Stream JS-rendered, więc extractor
        # `porndoecom` → `_vps_blocked_fallback.extract` (mobile WebView scrape).
        playback_sources = [
            RawPlaybackSource(
                origin=f"tube:{self.sitetag}",
                page_url=scene_url,
                duration_sec=duration_sec,
                thumbnail_url=thumbnail_url,
            )
        ]

        return RawScene(
            external_id=f"{self.sitetag}:{watch_id or scene_url}",
            title=title,
            description=description,
            release_date=release_date,
            duration_sec=duration_sec,
            url=scene_url,
            studio=studio,
            performers=performers,
            tags=tags,
            fingerprints=fingerprints,
            playback_sources=playback_sources,
        )
