"""RawMovie → NormalizedMovie. Reuse normalize_studio/performer/tag z scenes.py."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from app.connectors.base import RawMovie, RawMovieChapter, RawPlaybackSource
from app.normalize.scenes import (
    NormalizedPerformer,
    NormalizedStudio,
    NormalizedTag,
    normalize_performer,
    normalize_studio,
    normalize_tag,
)
from app.normalize.images import normalize_image_url
from app.normalize.text import clean_description, clean_text, normalize, slugify


# Okladki z sieci pandanetwork (i*.wp.com/pandanetwork.club/.../<numer>h.jpg) to kopie okladek
# Adult Empire pod tym samym numerem produktu. Zrodlo oddaje juz 404, a pamiec podreczna wp.com
# wygasa: 2026-10-12 40 z 40 losowych okladek martwych, zgloszenie 6799253d (Tushy Raw bez
# okladek). Oryginal z Adult Empire jest pod numerem z nazwy pliku (sprawdzone wzrokowo i po
# tytulach na probce).
_PANDA_POSTER_RE = re.compile(
    r"pandanetwork\.club/(?:.*?uploads/(\d{4})/(\d{2})/)?.*/(\d{6,8})(h?)(?:-\d)?\.(?:jpe?g|webp)",
    re.IGNORECASE,
)


def stable_poster_url(url: str | None) -> str | None:
    """Od pazdziernika 2026 pandanetwork zapisuje okladki pod samym numerem (`4938137.jpg`),
    ten sam numer produktu Adult Empire (sprawdzone wzrokowo, 6 z 6). Starsze nazwy bez "h"
    dawaly pomylki, wiec numer bez "h" przepisujemy tylko z katalogow od 2026/10.
    Zgloszenie 149df0b8: nowe filmy z pandamovies bez okladek."""
    if not url:
        return url
    m = _PANDA_POSTER_RE.search(url)
    if not m:
        return url
    year, month, pid, h = m.groups()
    if not h and (not year or (int(year), int(month)) < (2026, 10)):
        return url
    return f"https://imgs1cdn.adultempire.com/products/{pid[-2:]}/{pid}h.jpg"


@dataclass
class NormalizedMovie:
    external_id: str
    title: str
    title_normalized: str
    slug: str
    release_year: int | None
    release_date: date | None
    description: str | None
    duration_sec: int | None
    director: str | None
    country: str | None
    rating: float | None
    poster_url: str | None
    backdrop_url: str | None
    url: str | None

    studio: NormalizedStudio | None = None
    performers: list[NormalizedPerformer] = field(default_factory=list)
    tags: list[NormalizedTag] = field(default_factory=list)
    chapters: list[RawMovieChapter] = field(default_factory=list)
    playback_sources: list[RawPlaybackSource] = field(default_factory=list)
    cross_source_refs: dict[str, str] = field(default_factory=dict)
    poster_fallback_url: str | None = None
    """Oryginalna okladka ze zrodla, gdy `poster_url` przepisano na Adult Empire. AE nie ma
    obrazka dla czesci numerow (listopad 2026: 26 z 428 nowych filmow, gl. niemieckie DVD),
    wtedy resolver zostawia oryginal (zgloszenie e62bcc6b)."""


def normalize_movie(raw: RawMovie) -> NormalizedMovie:
    title = clean_text(raw.title)
    raw_poster = normalize_image_url(raw.poster_url, base=getattr(raw, "url", None))
    poster = stable_poster_url(raw_poster)
    return NormalizedMovie(
        external_id=raw.external_id,
        title=title,
        title_normalized=normalize(title),
        slug=slugify(title),
        release_year=raw.release_year,
        release_date=raw.release_date,
        description=clean_description(raw.description),
        duration_sec=raw.duration_sec,
        director=raw.director,
        country=raw.country,
        rating=raw.rating,
        poster_url=poster,
        backdrop_url=raw.backdrop_url,
        url=raw.url,
        studio=normalize_studio(raw.studio) if raw.studio else None,
        performers=[normalize_performer(p) for p in raw.performers],
        tags=[normalize_tag(t) for t in raw.tags],
        chapters=list(raw.chapters),
        playback_sources=list(raw.playback_sources),
        cross_source_refs=dict(raw.cross_source_refs),
        poster_fallback_url=raw_poster if poster != raw_poster else None,
    )
