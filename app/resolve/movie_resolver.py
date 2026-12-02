"""Resolver filmow: ten sam ref zrodla (path 1), potem dopasowanie do istniejacego filmu
(`find_movie_candidates` + `score_movie_candidate` + `triage_movie`), inaczej nowy film.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.movie import (
    Movie,
    MovieChapter,
    MovieExternalRef,
    MoviePerformer,
    MovieTag,
)
from app.models.movie_playback_source import MoviePlaybackSource
from app.models.performer import Performer
from app.normalize.movies import NormalizedMovie
from app.normalize.text import credited_alias, slugify
from app.resolve.movie_match import find_movie_candidates
from app.resolve.movie_score import (
    MovieScoreBreakdown,
    score_movie_candidate,
    triage_movie,
)
from app.resolve.performer_resolver import resolve_performer
from app.resolve.studio_resolver import resolve_studio
from app.resolve.tag_resolver import resolve_tag

log = logging.getLogger(__name__)


@dataclass
class MovieResolveResult:
    movie: Movie
    was_created: bool
    path: str  # 'same_source' | 'composite_auto' | 'composite_review' | 'new'
    score: float | None = None
    candidate_id: uuid.UUID | None = None


def resolve_movie(
    session: Session,
    *,
    norm: NormalizedMovie,
    source_id: uuid.UUID,
) -> MovieResolveResult:
    studio = resolve_studio(session, norm=norm.studio, source_id=source_id) if norm.studio else None
    studio_id = studio.id if studio else None

    # Path 1: same-source external_ref
    existing_ref = session.execute(
        select(MovieExternalRef).where(
            MovieExternalRef.source_id == source_id,
            MovieExternalRef.external_id == norm.external_id,
        )
    ).scalar_one_or_none()
    if existing_ref is not None:
        movie = session.get(Movie, existing_ref.movie_id)
        if movie is not None:
            _update_movie_fields(movie, norm, studio_id=studio_id)
            _sync_attached_entities(session, movie=movie, norm=norm, source_id=source_id)
            return MovieResolveResult(movie=movie, was_created=False, path="same_source")

    # Pre-resolve performerów (potrzebne dla cast Jaccard score)
    resolved_performers: list[tuple[uuid.UUID, str | None]] = []
    for p_norm in norm.performers:
        performer = resolve_performer(session, norm=p_norm, source_id=source_id)
        resolved_performers.append((performer.id, p_norm.as_alias_in_scene))
    performer_ids = [pid for pid, _ in resolved_performers]

    # Path 2: composite fuzzy
    candidates = find_movie_candidates(
        session,
        title_normalized=norm.title_normalized,
        studio_id=studio_id,
        release_year=norm.release_year,
    )
    best_movie: Movie | None = None
    best_breakdown: MovieScoreBreakdown | None = None
    for cand in candidates:
        breakdown = score_movie_candidate(
            session,
            candidate=cand,
            norm_title_normalized=norm.title_normalized,
            norm_release_year=norm.release_year,
            norm_studio_id=studio_id,
            norm_performer_ids=performer_ids,
        )
        if best_breakdown is None or breakdown.composite > best_breakdown.composite:
            best_movie = cand
            best_breakdown = breakdown

    if best_movie is not None and best_breakdown is not None:
        decision = triage_movie(best_breakdown.composite)
        if (
            decision == "review"
            and same_title_and_duration(best_movie, norm)
            and (best_breakdown.cast != 0.0 or shares_hoster_file(session, best_movie.id, norm))
        ):
            # Ten sam tytul i dlugosc co do 5 s to ten sam film (JPJ194 z pandamovies i mangoporn
            # tego samego dnia). Scorer tnie tytuly-kody i jednowyrazowe (no_words_cap), wiec
            # takie pary lezaly w kolejce "do sprawdzenia", ktorej nikt nie przeglada (decyzja
            # Jana 2026-11-09: laczyc samemu). Wyjatek: obie strony maja obsade i zadnej
            # wspolnej osoby ("Teens" Evasive Angles 2017 i Digital Playground, po 9-11 osob,
            # ta sama minuta), chyba ze to ten sam plik u hostera.
            decision = "auto"
        if decision == "auto":
            _update_movie_fields(best_movie, norm, studio_id=studio_id)
            _attach_external_ref(session, movie_id=best_movie.id, source_id=source_id, norm=norm)
            _sync_attached_entities(
                session, movie=best_movie, norm=norm, source_id=source_id,
                resolved=resolved_performers,
            )
            log.info(
                "movie auto-merge: %s ← incoming '%s' (score=%.2f)",
                best_movie.id, norm.title, best_breakdown.composite,
            )
            return MovieResolveResult(
                movie=best_movie,
                was_created=False,
                path="composite_auto",
                score=best_breakdown.composite,
            )
        if decision == "review":
            # Niepewne: osobny film. Kolejki "do sprawdzenia" juz nie zapisujemy, nikt jej nie
            # przegladal (decyzja Jana 2026-11-09).
            new_movie = _create_canonical(session, norm=norm, studio_id=studio_id)
            _attach_external_ref(session, movie_id=new_movie.id, source_id=source_id, norm=norm)
            _sync_attached_entities(
                session, movie=new_movie, norm=norm, source_id=source_id,
                resolved=resolved_performers,
            )
            return MovieResolveResult(
                movie=new_movie,
                was_created=True,
                path="composite_review",
                score=best_breakdown.composite,
                candidate_id=best_movie.id,
            )

    # Brak match → nowa kanoniczna
    movie = _create_canonical(session, norm=norm, studio_id=studio_id)
    _attach_external_ref(session, movie_id=movie.id, source_id=source_id, norm=norm)
    _sync_attached_entities(
        session, movie=movie, norm=norm, source_id=source_id, resolved=resolved_performers
    )
    return MovieResolveResult(movie=movie, was_created=True, path="new")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

SAME_DURATION_TOLERANCE_SEC = 5


def _embed_key(url: str | None) -> str:
    u = (url or "").strip().lower()
    for prefix in ("https://", "http://"):
        if u.startswith(prefix):
            u = u[len(prefix):]
    return u.removeprefix("www.")


def shares_hoster_file(session: Session, movie_id: uuid.UUID, norm: NormalizedMovie) -> bool:
    """Ten sam plik u hostera (adres embedu) jest juz przy filmie. Lustra mangoporn,
    pandamovies i streamporn wstawiaja te same pliki, czasem z innym studiem albo obsada.
    Jeden plik siedzi najwyzej w 3 filmach (sprawdzone 2026-11-09), wiec to nie atrapa."""
    keys = {_embed_key(pb.embed_url) for pb in norm.playback_sources if pb.embed_url}
    if not keys:
        return False
    rows = session.execute(
        select(MoviePlaybackSource.embed_url).where(
            MoviePlaybackSource.movie_id == movie_id,
            MoviePlaybackSource.embed_url.is_not(None),
        )
    ).scalars()
    return any(_embed_key(u) in keys for u in rows)


def same_title_and_duration(movie, norm) -> bool:
    """Identyczny znormalizowany tytul i dlugosc co do 5 s (obie znane)."""
    a, b = movie.duration_sec, norm.duration_sec
    return bool(
        movie.title_normalized
        and movie.title_normalized == norm.title_normalized
        and a and b and abs(a - b) <= SAME_DURATION_TOLERANCE_SEC
    )


def _ae_image_exists(url: str) -> bool:
    """GET bez czytania tresci: CDN Adult Empire odpowiada 415 na HEAD i na brak obrazka.
    Blad sieci liczy sie jako "jest", zeby chwilowa awaria AE nie zostawiala wygasajacych
    kopii z wp.com."""
    import httpx

    try:
        with httpx.stream(
            "GET", url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10.0, follow_redirects=True
        ) as r:
            return r.status_code == 200 and r.headers.get("content-type", "").startswith("image/")
    except httpx.HTTPError:
        return True


def _poster_for(norm: NormalizedMovie) -> str | None:
    """Okladka nowego filmu: adres z Adult Empire, gdy AE ma ten obrazek, inaczej oryginal
    ze zrodla. Sprawdzane tylko przy ustawianiu okladki, czyli raz na film."""
    if norm.poster_fallback_url and norm.poster_url and not _ae_image_exists(norm.poster_url):
        log.info("brak okladki AE %s, zostaje %s", norm.poster_url, norm.poster_fallback_url)
        return norm.poster_fallback_url
    return norm.poster_url


def _create_canonical(
    session: Session, *, norm: NormalizedMovie, studio_id: uuid.UUID | None
) -> Movie:
    movie = Movie(
        title=norm.title,
        title_normalized=norm.title_normalized,
        slug=norm.slug or slugify(norm.title),
        release_year=norm.release_year,
        release_date=norm.release_date,
        studio_id=studio_id,
        director=norm.director,
        country=norm.country,
        duration_sec=norm.duration_sec,
        description=norm.description,
        poster_url=_poster_for(norm),
        backdrop_url=norm.backdrop_url,
        rating=norm.rating,
    )
    session.add(movie)
    session.flush()
    return movie


def _update_movie_fields(
    movie: Movie, norm: NormalizedMovie, *, studio_id: uuid.UUID | None
) -> None:
    """Fill-in only, paradisehill jest primary, więc nie nadpisujemy ustawionych pól.
    Gdy doszłaby konkurencja źródeł (M5), dodamy source-rank logic jak w scene_resolver."""
    if norm.title and not movie.title:
        movie.title = norm.title
        movie.title_normalized = norm.title_normalized
    if norm.slug and not movie.slug:
        movie.slug = norm.slug
    if norm.release_year and not movie.release_year:
        movie.release_year = norm.release_year
    if norm.release_date and not movie.release_date:
        movie.release_date = norm.release_date
    if studio_id and not movie.studio_id:
        movie.studio_id = studio_id
    if norm.director and not movie.director:
        movie.director = norm.director
    if norm.country and not movie.country:
        movie.country = norm.country
    if norm.duration_sec and not movie.duration_sec:
        movie.duration_sec = norm.duration_sec
    if norm.description and not movie.description:
        movie.description = norm.description
    if norm.poster_url and not movie.poster_url:
        movie.poster_url = _poster_for(norm)
    if norm.backdrop_url and not movie.backdrop_url:
        movie.backdrop_url = norm.backdrop_url
    if norm.rating is not None and movie.rating is None:
        movie.rating = norm.rating


def _attach_external_ref(
    session: Session, *, movie_id: uuid.UUID, source_id: uuid.UUID, norm: NormalizedMovie
) -> None:
    existing = session.execute(
        select(MovieExternalRef).where(
            MovieExternalRef.source_id == source_id,
            MovieExternalRef.external_id == norm.external_id,
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            MovieExternalRef(
                source_id=source_id,
                external_id=norm.external_id,
                movie_id=movie_id,
                confidence=1.0,
                url=norm.url,
            )
        )
    elif norm.url and not existing.url:
        existing.url = norm.url


def _sync_attached_entities(
    session: Session,
    *,
    movie: Movie,
    norm: NormalizedMovie,
    source_id: uuid.UUID,
    resolved: list[tuple[uuid.UUID, str | None]] | None = None,
) -> None:
    """Obsada, tagi, rozdzialy i zrodla filmu. `resolved` = obsada juz rozwiazana przez
    resolver; bez tego (path 1) rozwiazujemy ja tutaj."""
    if resolved is None:
        resolved = []
        for p_norm in norm.performers:
            performer = resolve_performer(session, norm=p_norm, source_id=source_id)
            resolved.append((performer.id, p_norm.as_alias_in_scene))
    _sync_performers(session, movie_id=movie.id, resolved=resolved)
    _sync_tags(session, movie_id=movie.id, norm=norm, source_id=source_id)
    _sync_chapters(session, movie_id=movie.id, norm=norm)
    _sync_playback_sources(session, movie_id=movie.id, norm=norm)


def _sync_performers(
    session: Session,
    *,
    movie_id: uuid.UUID,
    resolved: list[tuple[uuid.UUID, str | None]],
) -> None:
    seen_ids: set[uuid.UUID] = set()
    for position, (performer_id, as_alias) in enumerate(resolved):
        if performer_id in seen_ids:
            continue
        seen_ids.add(performer_id)
        performer = session.get(Performer, performer_id)
        if performer is None:
            continue
        as_alias = credited_alias(as_alias, performer.canonical_name)
        existing = session.execute(
            select(MoviePerformer).where(
                MoviePerformer.movie_id == movie_id,
                MoviePerformer.performer_id == performer_id,
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                MoviePerformer(
                    movie_id=movie_id,
                    performer_id=performer_id,
                    position=position,
                    as_alias=as_alias,
                )
            )
        elif as_alias and not existing.as_alias:
            existing.as_alias = as_alias


def _sync_tags(
    session: Session,
    *,
    movie_id: uuid.UUID,
    norm: NormalizedMovie,
    source_id: uuid.UUID,
) -> None:
    # PostgreSQL INSERT ... ON CONFLICT DO NOTHING dla race-safe insert.
    # Bez tego concurrent movie ingests rzucały IntegrityError pk_movie_tags
    # (GOON-M, analogicznie do scene_tags GOON-H).
    seen_tag_ids: set[uuid.UUID] = set()
    for t_norm in norm.tags:
        tag = resolve_tag(session, norm=t_norm)
        if tag is None or tag.id in seen_tag_ids:
            continue
        seen_tag_ids.add(tag.id)
        stmt = (
            pg_insert(MovieTag.__table__)
            .values(movie_id=movie_id, tag_id=tag.id, source_id=source_id)
            .on_conflict_do_nothing(index_elements=["movie_id", "tag_id"])
        )
        session.execute(stmt)


def _sync_chapters(
    session: Session, *, movie_id: uuid.UUID, norm: NormalizedMovie
) -> None:
    """Idempotent: po `chapter_index`. Nowy chapter dodaje, istniejący update'uje pola
    ale nie kasuje nieprzysłanych, caller upserchuje co ma."""
    for raw_ch in norm.chapters:
        existing = session.execute(
            select(MovieChapter).where(
                MovieChapter.movie_id == movie_id,
                MovieChapter.chapter_index == raw_ch.chapter_index,
            )
        ).scalar_one_or_none()
        if existing is None:
            session.add(
                MovieChapter(
                    movie_id=movie_id,
                    chapter_index=raw_ch.chapter_index,
                    title=raw_ch.title,
                    start_sec=raw_ch.start_sec,
                    end_sec=raw_ch.end_sec,
                )
            )
        else:
            if raw_ch.title and not existing.title:
                existing.title = raw_ch.title
            if raw_ch.start_sec is not None and existing.start_sec is None:
                existing.start_sec = raw_ch.start_sec
            if raw_ch.end_sec is not None and existing.end_sec is None:
                existing.end_sec = raw_ch.end_sec


def _sync_playback_sources(
    session: Session, *, movie_id: uuid.UUID, norm: NormalizedMovie
) -> None:
    """Upsert po (origin, page_url), unique constraint w tabeli."""
    from app.extractors.hosters import seekplayer_engine
    from app.extractors.lulu import live_lulu_url

    for pb in norm.playback_sources:
        # Rodzina seekplayer (easyvidplayer, embedseek, upns, player4me) nie serwuje wideo
        # od 08.2026 i zostala wygaszona hurtem 27.08, ale ingest dopisywal nowe takie linki
        # (~1700 do 10.2026, zgloszenie e9fc12e8): czarny ekran albo minuta czekania.
        if seekplayer_engine.matches(pb.embed_url or pb.page_url or ""):
            continue
        existing = session.execute(
            select(MoviePlaybackSource).where(
                MoviePlaybackSource.origin == pb.origin,
                MoviePlaybackSource.page_url == pb.page_url,
            )
        ).scalar_one_or_none()
        # Martwe domeny lulu (bez DNS) na zywa, ten sam plik (app/extractors/lulu.py). page_url
        # zostaje bez zmian, bo to klucz upsertu (origin, page_url).
        embed_url = live_lulu_url(pb.embed_url) if pb.embed_url else pb.embed_url
        if existing is None:
            session.add(
                MoviePlaybackSource(
                    movie_id=movie_id,
                    origin=pb.origin,
                    page_url=pb.page_url,
                    embed_url=embed_url,
                    stream_url=pb.stream_url,
                    quality=pb.quality,
                    duration_sec=pb.duration_sec,
                    thumbnail_url=pb.thumbnail_url,
                    animated_thumbnail_url=pb.animated_thumbnail_url,
                )
            )
        else:
            if embed_url and not existing.embed_url:
                existing.embed_url = embed_url
            if pb.stream_url and not existing.stream_url:
                existing.stream_url = pb.stream_url
            if pb.thumbnail_url and not existing.thumbnail_url:
                existing.thumbnail_url = pb.thumbnail_url
            if pb.animated_thumbnail_url and not existing.animated_thumbnail_url:
                existing.animated_thumbnail_url = pb.animated_thumbnail_url
