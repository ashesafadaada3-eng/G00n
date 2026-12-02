"""XHamster.com, direct HTML scrape search results.

Search: `https://xhamster.com/search/<q>?page=<n>`
Scene URL: `https://xhamster.com/videos/<slug>-<id>`
"""
from __future__ import annotations

import re

from app.connectors.direct_scrapers._search_base import BaseSearchScraper

# Karty sa renderowane z JSON-a w HTML (`window.initials`): kazda ma `pageURL` i
# `thumbURL` (526x298 webp). Szukanie `<img>` w oknie tekstu gubilo polowe scen, bo
# ten sam link wystepuje dwa razy (miniatura i tytul), a img jest tylko przy pierwszym.
# Od 20.11.2026 JSON ma zwykle "/" zamiast "\/" i wzorzec tylko na "\/" nie lapal zadnej
# karty (57% nowych scen bez miniatury), wiec przyjmujemy obie postacie.
_JSON_CARD_RE = re.compile(
    r'"pageURL":"(https:(?:\\/|/){2}xhamster\.com(?:\\/|/)videos(?:\\/|/)[^"]+)","thumbURL":"([^"]+)"'
)

# Identyfikator na koncu sluga: `...-xh0DOH6` albo `...-3928056`. Bez tego szedl do tytulu
# (304 tys. + 134 tys. scen, zgloszenia 5.11.2026) i tytuly tej samej sceny nie byly rowne.
# Identyfikator ma cyfre albo wielka litere, wiec zwykle slowo ("...-xhamster") zostaje.
_SLUG_ID_TAIL_RE = re.compile(r"[-_](?:xh(?=[a-z0-9]*[A-Z0-9])[A-Za-z0-9]{4,6}|\d{5,9})$")


class XHamsterScraper(BaseSearchScraper):
    sitetag = "xhamstercom"
    _search_url_template = "https://xhamster.com/search/{query}?page={page}"
    _scene_url_re = re.compile(
        r'href="(?P<url>https://xhamster\.com/videos/(?P<slug>[a-z0-9_\-]+))"',
        re.IGNORECASE,
    )

    def _title_from_slug(self, slug: str) -> str:
        return super()._title_from_slug(_SLUG_ID_TAIL_RE.sub("", slug))

    def _thumbnail_map(self, listing_html: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for page_url, thumb in _JSON_CARD_RE.findall(listing_html):
            out[page_url.replace("\\/", "/")] = thumb.replace("\\/", "/")
        return out
