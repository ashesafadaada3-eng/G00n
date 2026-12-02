"""Adresy obrazkow ze scraperow w jednej postaci, zanim trafia do bazy.

Kazdy scraper poprawial je po swojemu albo wcale: `//cdn...` bez schematu (67 wierszy,
apka pokazywala pusty kafelek, bo /proxy/img bierze tylko http), `https:https://` z JSON-LD
neporn, `&amp;` z atrybutow, `\\/` z JSON-a, sciezki wzgledne. Przeglad 2026-11-09.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from app.normalize.text import unescape_html

_DOUBLE_SCHEME_RE = re.compile(r"^https?:(?=https?://)", re.IGNORECASE)


def normalize_image_url(url: str | None, base: str | None = None) -> str | None:
    """Pelny adres http(s) albo None (pusty, data:, wzgledny bez bazy)."""
    if not url or not url.strip():
        return None
    u = unescape_html(url.strip()).replace("\\/", "/")
    u = _DOUBLE_SCHEME_RE.sub("", u)
    if u.startswith("//"):
        u = "https:" + u
    elif not u.lower().startswith(("http://", "https://")):
        if not base or u.lower().startswith(("data:", "javascript:", "blob:")):
            return None
        u = urljoin(base, u)
    return u if u.lower().startswith(("http://", "https://")) else None
