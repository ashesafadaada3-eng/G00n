"""Komiks odczytany ze strony, zanim trafi do bazy (wspolne dla wszystkich parserow)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass
class ParsedChapter:
    url: str
    title: str | None
    position: int
    released_at: date | None = None
    views: int = 0
    # Strony rozdzialu, gdy parser ma je od razu (multporn: obrazki sa na stronie komiksu).
    # Bez nich API pobiera je przy pierwszym czytaniu.
    page_urls: list[str] | None = None


@dataclass
class ParsedComic:
    origin: str
    url: str
    title: str
    external_id: str | None = None
    cover_url: str | None = None
    description: str | None = None
    kind: str | None = None
    status: str | None = None
    artists: list[str] = field(default_factory=list)
    genres: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    parodies: list[str] = field(default_factory=list)
    characters: list[str] = field(default_factory=list)
    chapters: list[ParsedChapter] = field(default_factory=list)
    # Nazwy sprawdzane tylko przez blokade nieletnich, nie zapisywane jako tagi (tagi
    # uzytkownikow multporn: duzo smieci typu "Sussy baka", ale tez "Young").
    check_only_tags: list[str] = field(default_factory=list)
    # Drugi tytul tylko do szukania dubla: xyzcomics "NerdHolic 7" (czesc) = "NerdHolic" (seria),
    # a "The Fab 40" to caly tytul, wiec probujemy obu.
    alt_title: str | None = None
    # novelcrow nie podaje wyswietlen rozdzialow, tylko "Rank ... it has 25.7K views".
    rank_views: int = 0

    @property
    def views(self) -> int:
        return sum(c.views for c in self.chapters) or self.rank_views

    @property
    def site_updated_at(self) -> datetime | None:
        dates = [c.released_at for c in self.chapters if c.released_at]
        return datetime.combine(max(dates), datetime.min.time()) if dates else None
