"""Browse po WordPress REST (`/wp-json/wp/v2/posts?_embed=1`): jedna odpowiedz JSON na
strone daje link, date, tytul, miniature (featured_media), studio (taksonomia `category`)
i tagi (`post_tag`). Uzywaja tego perverzija, porndish i mypornerleak; roznia sie tylko
pobieraniem, obsada i miniatura zapasowa (haki nizej).
"""
from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

from app.connectors.base import (
    RawPerformer,
    RawPlaybackSource,
    RawScene,
    RawStudio,
    RawTag,
)
from app.connectors.direct_scrapers._browse_base import BaseBrowseScraper, phash_fingerprints
from app.extractors._fetch import FetchResult, page_get
from app.normalize.jsonld import iso_date
from app.normalize.text import slugify

log = logging.getLogger(__name__)

# Czlony tytulu „Studio, Obsada, Tytul" rozdziela polpauza albo dywiz ze spacjami, obsade
# przecinki, „and" i „&".
TITLE_SEP_RE = re.compile(r"\s[\u2013\u2014-]\s")
CAST_SPLIT_RE = re.compile(r"\s*(?:,|&|\band\b)\s*", re.IGNORECASE)
_NAME_WORD_RE = re.compile(r"^[A-Z][\w'.]*$")


def cast_names(cast: str) -> list[str]:
    """Nazwy z obsady w tytule. Tylko 2-4 slowa pisane wielka litera, bo pojedyncze imiona
    myla osoby (patrz performer_resolver)."""
    out: list[str] = []
    for name in CAST_SPLIT_RE.split(cast):
        words = name.split()
        if 2 <= len(words) <= 4 and all(_NAME_WORD_RE.match(w) for w in words):
            out.append(" ".join(words))
    return out


def dashed_title_cast(title: str, studio: str | None) -> list[str]:
    """Obsada z drugiego czlonu tytulu „Studio, Obsada, Tytul"."""
    parts = TITLE_SEP_RE.split(title)
    if len(parts) < 3:
        return []
    cast = parts[1].strip()
    if studio and slugify(cast) == slugify(studio):
        return []
    return cast_names(cast)


class BaseWpRestScraper(BaseBrowseScraper):
    base_url: str
    per_page = 20
    #: Taksonomia z obsada wystawiona w REST (mypornerleak: `actors`); None = brak.
    performer_taxonomy: str | None = None

    def _listing_url(self, page: int) -> str:
        return f"{self.base_url}/wp-json/wp/v2/posts?per_page={self.per_page}&page={page}&_embed=1"

    def _get(self, url: str) -> FetchResult:
        # porndish oddaje VPS-owi wyzwanie Cloudflare od 5.11.2026, wtedy przez proxy.
        return page_get(url, timeout=self._timeout)

    def _fallback_thumb(self, link: str) -> str | None:
        """Miniatura, gdy REST nie ma featured media."""
        return None

    def _title_performers(self, title: str, studio: RawStudio | None) -> list[str]:
        """Obsada z tytulu, gdy REST jej nie wystawia."""
        return []

    def crawl_page(self, page: int) -> list[RawScene] | None:
        try:
            res = self._get(self._listing_url(page))
        except Exception as e:
            log.warning("%s REST fetch failed (page %d): %s", self.sitetag, page, e)
            return None
        # 400 (rest_post_invalid_page_number) za ostatnia strona = koniec katalogu.
        # Inny kod (403 Cloudflare, 5xx) to awaria, nie koniec.
        if res.status_code == 400:
            return []
        if res.status_code != 200:
            log.warning("%s REST HTTP %s (page %d)", self.sitetag, res.status_code, page)
            return None
        try:
            posts = json.loads(res.text)
        except ValueError:
            log.warning("%s REST: bad JSON page %d", self.sitetag, page)
            return None
        if not isinstance(posts, list) or not posts:
            return []
        # Wpis, ktory padl, nie moze zatrzymac strony; strona bez ani jednej sceny nie jest
        # koncem katalogu (xtapes pobiera strone kazdego wpisu, `_page_scenes` to rozstrzyga).
        out: list[RawScene] = []
        failed = 0
        for p in posts:
            try:
                scene = self._scene(p)
            except Exception as e:
                log.info("%s REST wpis %s: %s", self.sitetag, p.get("link"), e)
                failed += 1
                continue
            if scene is not None:
                out.append(scene)
        log.info("%s REST page %d: %d scenes", self.sitetag, page, len(out))
        return self._page_scenes(page, len(posts), out, failed)

    def _scene(self, p: dict[str, Any]) -> RawScene | None:
        link = (p.get("link") or "").strip()
        title = html.unescape((p.get("title") or {}).get("rendered", "")).strip()
        if not link or not title:
            return None
        emb = p.get("_embedded") or {}
        fm = emb.get("wp:featuredmedia") or []
        thumb = (fm[0].get("source_url") if fm and isinstance(fm[0], dict) else None) or None
        thumb = thumb or self._fallback_thumb(link)

        studio: RawStudio | None = None
        tags: list[RawTag] = []
        performers: list[RawPerformer] = []
        seen: set[str] = set()
        for group in emb.get("wp:term") or []:
            if not group:
                continue
            tax = group[0].get("taxonomy")
            if tax == "category" and studio is None:
                sname = (group[0].get("name") or "").strip()
                if sname:
                    studio = RawStudio(
                        external_id=f"{self.sitetag}:studio:{slugify(sname)}", name=sname, slug=slugify(sname)
                    )
            elif self.performer_taxonomy and tax == self.performer_taxonomy:
                for g in group:
                    name = (g.get("name") or "").strip()
                    sl = slugify(name)
                    if name and f"p:{sl}" not in seen:
                        seen.add(f"p:{sl}")
                        performers.append(RawPerformer(external_id=f"{self.sitetag}:performer:{sl}", name=name))
            elif tax == "post_tag":
                for g in group:
                    name = (g.get("name") or "").strip()
                    sl = (g.get("slug") or slugify(name)).strip()
                    if name and f"t:{sl}" not in seen:
                        seen.add(f"t:{sl}")
                        tags.append(RawTag(external_id=f"{self.sitetag}:tag:{sl}", name=name, slug=sl))
        if not performers:
            performers = [
                RawPerformer(external_id=f"{self.sitetag}:performer:{slugify(n)}", name=n)
                for n in self._title_performers(title, studio)
            ]

        fingerprints = phash_fingerprints(thumb, referer=self.base_url + "/")

        return RawScene(
            external_id=f"{self.sitetag}:{link}",
            title=title,
            release_date=iso_date(p.get("date")),
            url=link,
            studio=studio,
            performers=performers,
            tags=tags,
            fingerprints=fingerprints,
            playback_sources=[
                RawPlaybackSource(origin=f"tube:{self.sitetag}", page_url=link, thumbnail_url=thumb)
            ],
        )
