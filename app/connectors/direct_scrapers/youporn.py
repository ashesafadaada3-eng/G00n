"""YouPorn.com, direct HTML scrape search results.

Search: `https://www.youporn.com/search/?query=<q>&page=<n>`
Scene URL: `https://www.youporn.com/watch/<id>/<slug>/`
"""
from __future__ import annotations

import re

from app.connectors.direct_scrapers._search_base import BaseSearchScraper


def canonical_path(path: str) -> str:
    """`/watch/<id>/<slug>/` bez zapytania, zawsze z koncowym ukosnikiem: jedna postac dla
    wyszukiwania i listingu. Zrodla odtwarzania sa unikalne po (origin, page_url), a
    wyszukiwanie gubilo ukosnik, wiec ta sama scena wchodzila dwa razy (2.11.2026: 63 tys.
    adresow z ukosnikiem wobec 31 tys. bez, 3,6 tys. id w obu postaciach; przeglad kodu)."""
    return path.split("?", 1)[0].split("#", 1)[0].rstrip("/") + "/"


class YouPornScraper(BaseSearchScraper):
    sitetag = "youporncom"
    _search_url_template = "https://www.youporn.com/search/?query={query}&page={page}"
    _scene_url_re = re.compile(
        r'href="(?P<url>/watch/(?P<id>\d+)/(?P<slug>[a-z0-9_\-]+))/?"',
        re.IGNORECASE,
    )

    def _scene_url_from_match(self, m):
        return canonical_path(m.group("url"))

    def _slug_from_match(self, m, scene_url):
        return m.group("slug")
