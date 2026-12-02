"""mypornerleak.com, performer-page listing scrape (search-based, performer-driven).

2026-06-16 fix (zamrożony od 05-07): treść serwowana jest pod subdomeną
`w8.mypornerleak.com` (load-balancer wN.), a stary regex szukał scen na gołym
`mypornerleak.com/<slug>/` → 0 trafień. Kanoniczny host i tak serwuje stronę
listingu i sceny, więc fetchujemy `mypornerleak.com/actor/<slug>/` a linki scen
normalizujemy wN.→ kanoniczny (stabilny page_url/dedup).

Wszystko z LISTINGU (bez detail-fetcha), karta `<article>` koduje metadane:
  - klasa `actors-<slug>` (multi) → performerzy; `category-<slug>` (multi) → tagi
  - `<a href title="...">` → URL sceny + czysty tytuł
  - `<span class="duration">MM:SS|HH:MM:SS`
  - `<img data-src>` → thumbnail

Bez studia: mypornerleak to repost leaków OnlyFans/amatorskich (brak studyjnego
źródła). Playback przez extractor `mypornerleakcom` (_embed_iframe → hoster).
"""
from __future__ import annotations

import html
import logging
import re
from collections.abc import Iterator

from app.connectors.base import RawPerformer, RawPlaybackSource, RawScene, RawTag
from app.connectors.direct_scrapers._browse_base import clock_seconds
from app.connectors.direct_scrapers._search_base import BaseSearchScraper
from app.extractors._fetch import page_get
from app.normalize.text import slugify

log = logging.getLogger(__name__)

_BASE = "https://mypornerleak.com"
_ARTICLE_RE = re.compile(r'<article[^>]*\bclass="([^"]+)"', re.IGNORECASE)
_LINK_RE = re.compile(r'<a\s+href="([^"]+)"\s+title="([^"]+)"', re.IGNORECASE)
_DURATION_RE = re.compile(r'class="duration">(?:<[^>]+>)*\s*(\d{1,2}:\d{2}(?::\d{2})?)', re.IGNORECASE)
# Do 2026-09 karty mialy lazy `data-src`, teraz zwykle `src` (class video-main-thumb);
# stary wzorzec zostawial 59% zrodel bez miniatury (zgloszenie 94e1da85).
_THUMB_RE = re.compile(r'<img[^>]+(?:data-src|src)="(https?://[^"]+\.(?:jpg|jpeg|png|webp)[^"]*)"', re.IGNORECASE)
_WN_HOST_RE = re.compile(r"https?://w\d+\.mypornerleak\.com", re.IGNORECASE)
# Slug aktora bywa z podkreslnikiem (actors-rita_faez); porownujemy po zamianie na "-".
_CLASS_ACTOR_RE = re.compile(r"\bactors-([a-z0-9_-]+)")
_CLASS_CAT_RE = re.compile(r"\bcategory-([a-z0-9-]+)")


def _name_from_slug(slug: str) -> str:
    return " ".join(w.capitalize() for w in slug.split("-") if w)


class MyPornerLeakScraper(BaseSearchScraper):
    sitetag = "mypornerleakcom"

    def search(
        self, query: str, *, page: int = 1, limit: int | None = None
    ) -> Iterator[RawScene]:
        actor_slug = slugify(query)
        if not actor_slug:
            return
        url = f"{_BASE}/actor/{actor_slug}/" + (f"page/{page}/" if page > 1 else "")
        try:
            r = page_get(url, timeout=self._timeout)
        except Exception as e:
            log.warning("mypornerleak actor-page fetch failed (%s): %s", url, e)
            return
        if r.status_code != 200:
            return
        # Nieistniejacego aktora WordPress przekierowuje na podobny wpis. W wpisie <article> to
        # sam post, a jego pierwszy link prowadzi do strony aktora: powstawala "scena" o tytule
        # z nazwiskiem i adresem /actor/, ktora w apce otwierala liste filmow (zgloszenie
        # b14adb47, 3.11.2026: 1257 takich od pazdziernika).
        if "/actor/" not in (r.url or url):
            return

        text = r.text
        anchors = list(_ARTICLE_RE.finditer(text))
        seen: set[str] = set()
        yielded = 0
        for idx, m in enumerate(anchors):
            cls = m.group(1)
            win_end = anchors[idx + 1].start() if idx + 1 < len(anchors) else m.end() + 1500
            window = text[m.start():win_end]

            link_m = _LINK_RE.search(window)
            if not link_m:
                continue
            scene_url = _WN_HOST_RE.sub(_BASE, link_m.group(1)).rstrip("/") + "/"
            if scene_url in seen or "/actor/" in scene_url:
                continue
            seen.add(scene_url)
            title = html.unescape(link_m.group(2)).strip()
            if not title:
                continue

            dur_m = _DURATION_RE.search(window)
            duration_sec = clock_seconds(dur_m.group(1)) if dur_m else None
            thumb_m = _THUMB_RE.search(window)
            thumb = thumb_m.group(1) if thumb_m else None

            # Performerzy + tagi z klasy <article>. Na stronie aktora kazdy wpis ma klase
            # actors-<slug>. Nieistniejacego aktora WordPress przekierowuje na podobny wpis
            # (adriana-lima -> wpis Adriany Chechik), a jego "podobne filmy" dostawaly szukane
            # nazwisko (zgloszenie 9c1794e3: Adriana Lima na scenie Kitany Montany). Bierzemy
            # wiec tylko wpisy z klasa szukanego aktora.
            actor_slugs = list(
                dict.fromkeys(am.group(1).replace("_", "-") for am in _CLASS_ACTOR_RE.finditer(cls))
            )
            if actor_slug not in actor_slugs:
                continue
            performers = [
                RawPerformer(external_id=f"{self.sitetag}:performer:{sl}", name=_name_from_slug(sl))
                for sl in actor_slugs
            ]

            tags: list[RawTag] = []
            seen_tag: set[str] = set()
            for cm in _CLASS_CAT_RE.finditer(cls):
                sl = re.sub(r"-(porn|leaks?|videos?)$", "", cm.group(1))
                if not sl or sl in seen_tag:
                    continue
                seen_tag.add(sl)
                tags.append(RawTag(external_id=f"{self.sitetag}:tag:{sl}", name=_name_from_slug(sl), slug=sl))

            yield RawScene(
                external_id=f"{self.sitetag}:{scene_url}",
                title=title,
                duration_sec=duration_sec,
                url=scene_url,
                performers=performers,
                tags=tags,
                playback_sources=[
                    RawPlaybackSource(
                        origin=f"tube:{self.sitetag}",
                        page_url=scene_url,
                        duration_sec=duration_sec,
                        thumbnail_url=thumb,
                    )
                ],
            )
            yielded += 1
            if limit is not None and yielded >= limit:
                return
