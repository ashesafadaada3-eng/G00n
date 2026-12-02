"""Wszystkie strony z komiksami pod jednym interfejsem (1.12.2026).

Kazda strona ma: `origin`, `listing_urls(page)` (adresy komiksow z listy najnowszych, strony
od 1), `fetch_comic(url)` (ParsedComic), `fetch_chapter_pages(url)` (adresy obrazkow) i
`owns(url)`. Madara: allporncomic i novelcrow (app/comics/madara.py), multporn: Drupal
(app/comics/multporn.py), xyzcomics: REST WordPressa (app/comics/xyzcomics.py).
"""
from __future__ import annotations

from typing import Protocol

from app.comics import madara, multporn, xyzcomics
from app.comics.parsed import ParsedComic


class ComicSite(Protocol):
    origin: str

    def listing_urls(self, page: int) -> list[str]: ...

    def fetch_comic(self, url: str) -> ParsedComic: ...

    def fetch_chapter_pages(self, url: str) -> list[str]: ...

    def owns(self, url: str) -> bool: ...


SITES: dict[str, ComicSite] = {**madara.SITES, multporn.ORIGIN: multporn.SITE, xyzcomics.ORIGIN: xyzcomics.SITE}


def site_for_url(url: str) -> ComicSite | None:
    return next((s for s in SITES.values() if s.owns(url)), None)
