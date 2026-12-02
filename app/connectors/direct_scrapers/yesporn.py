"""yesporn.vip, latest-vids browse scraper (KVS). Re-upy scen studyjnych (Brazzers,
TeamSkeet, Vixen...), stad dobre dopasowanie do kanonu.

Przebudowa strony ok. 2026-10-22 (od tej pory parser odrzucal kazda scene):
  - zniknely JSON-LD VideoObject i meta `video:*`; dlugosc i data sa w blokach
    `count-item` pod tytulem, rozpoznawanych po ikonie (`icon-oclock`, `icon-calendar`,
    data jako MM/DD/RRRR); tytul w `<h1 class="title">`, opis i miniatura w `og:*`;
  - `/latest-updates/` podaje losowe filmy z calego katalogu, wiec strona 1 to `/rss/`
    (12 najnowszych po `pubDate`); dalsze strony `/latest-updates/N/` zostaja do
    przekopywania katalogu (deep-crawl, zawsze jako backfill, patrz `latest_pages`);
  - slugi kanalow, modelek i tagow dostaly nowa sol (`-7p9mk0`, `-ruge9c`, `-befyo6`),
    wiec w external_id zapisujemy slug bez soli.

Wycinki (od tej samej przebudowy): czesc filmow ma tylko 8-minutowy `<id>_trim.mp4`, a
przycisk "FULL SCENE" prowadzi do reklamy studia. Takie strony pomijamy; jako osobne sceny
8:00 nie laczyly sie z pelnymi i zasmiecaly strony studiow (zgloszenie 79c5cbef, 2026-10-30).

Studio i obsada: linki `<a class="btn gold" href=".../channels|models/<slug>/">`.
Tagi: `div.tags-row`, same male litery; obok kategorii (nazwy jak w TPDB) serwis wkleja
nazwiska z obsady, nazwe studia i stale `ddca`, te odsiewamy.
External_id sceny: numer z `/video/<id>/`.

Playback: KVS function/0 + license_code, extractor `yespornvip` → `_kvs.resolve_kvs`.
"""
from __future__ import annotations

import html as html_mod
import logging
import re
from datetime import date

from app.connectors.base import (
    RawPerformer,
    RawPlaybackSource,
    RawScene,
    RawStudio,
    RawTag,
)
from app.connectors.direct_scrapers._browse_base import (
    BaseBrowseScraper,
    SceneSkipped,
    meta_content,
    phash_fingerprints,
)
from app.normalize.text import slugify

log = logging.getLogger(__name__)

_BASE = "https://yesporn.vip"

_SCENE_URL_RE = re.compile(r'href="(https://yesporn\.vip/video/(\d+)/[a-z0-9\-]+/)"', re.IGNORECASE)
_VIDEO_ID_RE = re.compile(r"/video/(\d+)/", re.IGNORECASE)
_TITLE_RE = re.compile(r'<h1 class="title">(.*?)</h1>', re.DOTALL)
_STUDIO_LINK_RE = re.compile(
    r'<a\s+class="btn\s+gold"\s+href="https://yesporn\.vip/channels/([a-z0-9\-]+)/"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_PERFORMER_LINK_RE = re.compile(
    r'<a\s+class="btn\s+gold"\s+href="https://yesporn\.vip/models/([a-z0-9\-]+)/"[^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAGS_ROW_RE = re.compile(r'<div class="block tags-row[^"]*">(.*?)</div>', re.DOTALL)
_TAG_LINK_RE = re.compile(r'<a href="https://yesporn\.vip/tags/[^"]+">([^<]+)</a>')
_SALT_RE = re.compile(r"-[a-z0-9]{6}$")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SKIP_TAGS = frozenset({"ddca"})
# Player KVS: `video_url: '.../<id>_trim.mp4/'` = sam wycinek bez pelnej sceny.
TRIM_RE = re.compile(r"video_url\s*:\s*'[^']*_trim\.mp4")


def _count_item(detail_html: str, icon: str) -> str | None:
    """Wartosc z bloku `count-item` pod tytulem, rozpoznanego po ikonie."""
    m = re.search(
        rf'<div class="count-item">\s*<i>\s*<svg class="svg-icon {icon}">.*?</svg>\s*</i>\s*([^<]+?)\s*</div>',
        detail_html,
        re.DOTALL,
    )
    return m.group(1).strip() if m else None


def _clock_sec(value: str | None) -> int | None:
    """`38:30` / `1:02:03` → sekundy."""
    if not value or not re.fullmatch(r"\d{1,2}(?::\d{2}){1,2}", value):
        return None
    total = 0
    for part in value.split(":"):
        total = total * 60 + int(part)
    return total or None


def _us_date(value: str | None) -> date | None:
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", value or "")
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None


def _link_text(raw: str) -> str:
    return " ".join(html_mod.unescape(_HTML_TAG_RE.sub("", raw)).split())


def _unsalted(slug: str) -> str:
    return _SALT_RE.sub("", slug.strip())


class YesPornVipScraper(BaseBrowseScraper):
    sitetag = "yespornvip"
    # Tylko RSS jest po dacie. Browse-latest bralo strony 1-5, a deep-crawl liczyl strone 2
    # jako najnowsze, wiec losowe stare filmy wchodzily jako nowosci (przeglad kodu 2.11.2026).
    latest_pages = 1

    def _listing_url(self, page: int) -> str:
        return f"{_BASE}/rss/" if page <= 1 else f"{_BASE}/latest-updates/{page}/"

    def _extract_scene_urls(self, listing_html: str) -> list[str]:
        # RSS ma ten sam `href` w opisie wpisu, wiec jeden regex obsluguje obie strony.
        return list(dict.fromkeys(m.group(1) for m in _SCENE_URL_RE.finditer(listing_html)))

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        tm = _TITLE_RE.search(detail_html)
        title = _link_text(tm.group(1)) if tm else (meta_content(detail_html, property="og:title") or "")
        if not title:
            log.info("yesporn: brak tytulu na %s", scene_url)
            return None
        if TRIM_RE.search(detail_html):
            # Celowe pominiecie, nie blad parsera: RSS z samymi wycinkami to nie awaria
            # listingu (alarm GOON-8Q, 3.11.2026).
            raise SceneSkipped("sam wycinek 8 min")
        video_id_m = _VIDEO_ID_RE.search(scene_url)
        duration_sec = _clock_sec(_count_item(detail_html, "icon-oclock"))
        thumbnail_url = meta_content(detail_html, property="og:image")

        studio: RawStudio | None = None
        if sm := _STUDIO_LINK_RE.search(detail_html):
            name = _link_text(sm.group(2))
            if name:
                slug = _unsalted(sm.group(1))
                studio = RawStudio(external_id=f"{self.sitetag}:channel:{slug}", name=name, slug=slug)

        performers: list[RawPerformer] = []
        for m in _PERFORMER_LINK_RE.finditer(detail_html):
            name = _link_text(m.group(2))
            slug = _unsalted(m.group(1))
            if name and all(p.external_id != f"{self.sitetag}:performer:{slug}" for p in performers):
                performers.append(RawPerformer(external_id=f"{self.sitetag}:performer:{slug}", name=name))

        not_tags = {slugify(p.name) for p in performers} | ({slugify(studio.name)} if studio else set())
        tags: list[RawTag] = []
        if row := _TAGS_ROW_RE.search(detail_html):
            for raw in _TAG_LINK_RE.findall(row.group(1)):
                name = html_mod.unescape(raw).strip()
                slug = slugify(name)
                if not slug or name in _SKIP_TAGS or slug in not_tags or any(t.slug == slug for t in tags):
                    continue
                # Male litery na stronie; nazwa jak w TPDB („doggystyle - standing" → „Doggystyle - Standing").
                tags.append(RawTag(
                    external_id=f"{self.sitetag}:tag:{slug}",
                    name=" ".join(w[:1].upper() + w[1:] for w in name.split(" ")),
                    slug=slug,
                ))

        fingerprints = phash_fingerprints(thumbnail_url, referer=_BASE + "/")

        return RawScene(
            external_id=f"{self.sitetag}:{video_id_m.group(1) if video_id_m else scene_url}",
            title=title,
            description=meta_content(detail_html, property="og:description") or None,
            release_date=_us_date(_count_item(detail_html, "icon-calendar")),
            duration_sec=duration_sec,
            url=scene_url,
            studio=studio,
            performers=performers,
            tags=tags,
            fingerprints=fingerprints,
            playback_sources=[
                RawPlaybackSource(
                    origin=f"tube:{self.sitetag}",
                    page_url=scene_url,
                    duration_sec=duration_sec,
                    thumbnail_url=thumbnail_url,
                )
            ],
        )
