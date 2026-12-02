"""Browse po kanale RSS WordPressa (`/feed/?paged=N`): tytul, link, data (`pubDate`) i
kategorie z feedu, ze strony odcinka tylko miniatura. Uzywaja tego hentaigasm i
hentaiplay, gdzie strona odcinka nie ma daty, a `/genre/` w HTML to chmura z sidebara.
"""
from __future__ import annotations

import html as html_mod
import logging
import re
from email.utils import parsedate_to_datetime

from app.connectors.base import RawPlaybackSource, RawScene, RawTag
from app.connectors.direct_scrapers._browse_base import BaseBrowseScraper
from app.extractors._fetch import page_get
from app.normalize.text import slugify

log = logging.getLogger(__name__)

_ITEM_RE = re.compile(r"<item>(.*?)</item>", re.DOTALL)
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.DOTALL)
_PUBDATE_RE = re.compile(r"<pubDate>(.*?)</pubDate>", re.DOTALL)
_CATEGORY_RE = re.compile(r"<category><!\[CDATA\[(.*?)\]\]></category>", re.DOTALL)


class BaseWpFeedScraper(BaseBrowseScraper):
    base_url: str
    #: Miniatura ze strony odcinka (grupa 1); ukosniki `\/` zamieniamy na `/`.
    thumb_re: re.Pattern[str]
    #: Kategorie techniczne, ktore nie sa tagami tresci (male litery).
    skip_tags: frozenset[str] = frozenset()

    def _listing_url(self, page: int) -> str:
        return f"{self.base_url}/feed/" if page <= 1 else f"{self.base_url}/feed/?paged={page}"

    def crawl_page(self, page: int) -> list[RawScene] | None:
        try:
            res = page_get(self._listing_url(page), timeout=self._timeout)
            res.raise_for_status()
        except Exception as e:
            log.warning("%s: feed strona %d fail: %s", self.sitetag, page, e)
            return None
        items = _ITEM_RE.findall(res.text)
        if not items:
            return []
        link_re = re.compile(rf"<link>\s*(https?://{re.escape(self.base_url.split('://', 1)[1])}/[^<\s]+?)\s*</link>")
        out: list[RawScene] = []
        for item in items:
            lm = link_re.search(item)
            tm = _TITLE_RE.search(item)
            title = html_mod.unescape(tm.group(1)).strip() if tm else ""
            if not lm or not title:
                continue
            url = lm.group(1).strip()
            release_date = None
            if dm := _PUBDATE_RE.search(item):
                try:
                    release_date = parsedate_to_datetime(dm.group(1).strip()).date()
                except (TypeError, ValueError):
                    pass
            tags: list[RawTag] = []
            seen: set[str] = set()
            for raw_cat in _CATEGORY_RE.findall(item):
                name = html_mod.unescape(raw_cat).strip()
                slug = slugify(name)
                if not slug or slug in seen or name.lower() in self.skip_tags or name.isdigit():
                    continue
                seen.add(slug)
                tags.append(RawTag(external_id=f"{self.sitetag}:tag:{slug}", name=name, slug=slug))
            out.append(
                RawScene(
                    external_id=f"{self.sitetag}:{url.rstrip('/').rsplit('/', 1)[-1]}",
                    title=title,
                    release_date=release_date,
                    url=url,
                    tags=tags,
                    playback_sources=[
                        RawPlaybackSource(
                            origin=f"tube:{self.sitetag}", page_url=url, thumbnail_url=self._thumb(url)
                        )
                    ],
                )
            )
        return out

    def _thumb(self, url: str) -> str | None:
        """Brak miniatury nie dyskwalifikuje odcinka, reszta metadanych jest z feedu."""
        try:
            det = page_get(url, timeout=self._timeout)
            det.raise_for_status()
        except Exception as e:
            log.info("%s: miniaturka fail %s: %s", self.sitetag, url, e)
            return None
        m = self.thumb_re.search(det.text)
        return m.group(1).strip().replace("\\/", "/") if m else None
