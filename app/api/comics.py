"""Komiksy w apce (26.11.2026): lista, szczegoly, strony rozdzialu, postep czytania, ulubione.

Obrazki z cdn.allporncomic.com i multporn.net telefon pobiera wprost. novelcrow.com chowa obrazki za
Cloudflare, ktory odrzuca klientow bez odcisku przegladarki (OkHttp telefonu i httpx dostaja
403 "Attention Required"), wiec te ida przez /proxy/img z pobieraniem jak Chrome (`_img`).
Adresy stron rozdzialu pobieramy przy pierwszym czytaniu i trzymamy w comic_chapters.page_urls
(multporn ma je na stronie komiksu, wiec zapisuje je juz import).
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime
from typing import Annotated
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.device import get_device_id
from app.auth import require_api_key
from app.comics.madara import ComicGone, original_image
from app.comics.sites import site_for_url
from app.db import get_session
from app.models.blacklist import BlacklistedTag
from app.models.comic import (
    Comic,
    ComicArtist,
    ComicArtistLink,
    ComicChapter,
    ComicReadProgress,
    ComicSource,
    ComicTag,
    FavoriteComic,
)
from app.models.tag import Tag

log = logging.getLogger(__name__)

router = APIRouter(tags=["comics"], dependencies=[Depends(require_api_key)])

_SORTS = {"latest", "popular", "title", "added"}
_IMPERSONATED_HOSTS = ("novelcrow.com",)


def _img(url: str | None) -> str | None:
    """Adres obrazka dla telefonu: wprost albo przez proxy z odciskiem Chrome."""
    if not url:
        return url
    host = urlparse(url).hostname or ""
    if not any(host == h or host.endswith("." + h) for h in _IMPERSONATED_HOSTS):
        return url
    from app.api.stream_proxy import make_token

    token = make_token(
        url, f"https://{host}/", ttl_sec=30 * 24 * 3600, stable_bucket_sec=7 * 24 * 3600, impersonate=True
    )
    ext = os.path.splitext(url.split("?")[0])[1].lstrip(".") or "jpg"
    return f"/proxy/img/{token}/img.{ext}"
_TAG_KINDS = {"genre", "tag", "parody", "character"}


class ComicNameOut(BaseModel):
    slug: str
    name: str


class ComicProgressOut(BaseModel):
    chapter_id: uuid.UUID | None = None
    chapter_position: int | None = None
    page_index: int = 0
    finished: bool = False
    last_read_at: datetime | None = None


class ComicCardOut(BaseModel):
    id: uuid.UUID
    title: str
    cover_url: str | None = None
    chapter_count: int = 0
    views: int = 0
    kind: str | None = None
    status: str | None = None
    artists: list[ComicNameOut] = []
    site_updated_at: datetime | None = None
    is_favorite: bool = False
    progress: ComicProgressOut | None = None


class ComicListOut(BaseModel):
    items: list[ComicCardOut]
    total: int
    page: int
    per_page: int


class ComicChapterOut(BaseModel):
    id: uuid.UUID
    title: str | None = None
    position: int
    page_count: int | None = None
    released_at: str | None = None


class ComicSourceOut(BaseModel):
    origin: str
    url: str
    chapter_count: int


class ComicDetailOut(ComicCardOut):
    description: str | None = None
    cover_full_url: str | None = None
    genres: list[ComicNameOut] = []
    tags: list[ComicNameOut] = []
    parodies: list[ComicNameOut] = []
    characters: list[ComicNameOut] = []
    chapters: list[ComicChapterOut] = []
    sources: list[ComicSourceOut] = []


class ComicPagesOut(BaseModel):
    comic_id: uuid.UUID
    chapter_id: uuid.UUID
    title: str | None = None
    position: int
    pages: list[str]
    prev_chapter_id: uuid.UUID | None = None
    next_chapter_id: uuid.UUID | None = None


class ComicProgressIn(BaseModel):
    chapter_id: uuid.UUID
    page_index: int = 0
    finished: bool = False


class ComicTagCountOut(BaseModel):
    slug: str
    name: str
    count: int


# ---------------------------------------------------------------- pomocnicze


def _hidden_clauses(session: Session, device_id: str) -> list:
    """Filtr tresci urzadzenia: ukryte tagi i "Hide gay, bi and trans" (tagi z grupy)."""
    from app.api.scenes import _blacklist_kinds

    kinds = _blacklist_kinds(session, device_id)
    clauses = []
    if "tag" in kinds:
        clauses.append(~exists().where(
            ComicTag.comic_id == Comic.id,
            ComicTag.tag_id.in_(select(BlacklistedTag.tag_id).where(BlacklistedTag.device_id == device_id)),
        ))
    if "lgbt" in kinds:
        from app.content_filters import lgbt_ids

        tag_ids = lgbt_ids(session).tags
        if tag_ids:
            clauses.append(~exists().where(ComicTag.comic_id == Comic.id, ComicTag.tag_id.in_(tag_ids)))
    return clauses


def _artists_for(session: Session, comic_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[ComicNameOut]]:
    out: dict[uuid.UUID, list[ComicNameOut]] = {}
    if not comic_ids:
        return out
    rows = session.execute(
        select(ComicArtistLink.comic_id, ComicArtist.slug, ComicArtist.name)
        .join(ComicArtist, ComicArtist.id == ComicArtistLink.artist_id)
        .where(ComicArtistLink.comic_id.in_(comic_ids))
        .order_by(ComicArtist.name)
    ).all()
    for cid, slug, name in rows:
        out.setdefault(cid, []).append(ComicNameOut(slug=slug, name=name))
    return out


def _progress_for(session: Session, device_id: str, comic_ids: list[uuid.UUID]) -> dict[uuid.UUID, ComicProgressOut]:
    if not comic_ids:
        return {}
    rows = session.execute(
        select(ComicReadProgress, ComicChapter.position)
        .outerjoin(ComicChapter, ComicChapter.id == ComicReadProgress.chapter_id)
        .where(ComicReadProgress.device_id == device_id, ComicReadProgress.comic_id.in_(comic_ids))
    ).all()
    return {
        p.comic_id: ComicProgressOut(
            chapter_id=p.chapter_id, chapter_position=pos, page_index=p.page_index,
            finished=p.finished, last_read_at=p.last_read_at,
        )
        for p, pos in rows
    }


def _favorites_for(session: Session, device_id: str, comic_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    if not comic_ids:
        return set()
    return set(session.execute(
        select(FavoriteComic.comic_id).where(
            FavoriteComic.device_id == device_id, FavoriteComic.comic_id.in_(comic_ids)
        )
    ).scalars())


def _cards(session: Session, device_id: str, comics: list[Comic]) -> list[ComicCardOut]:
    ids = [c.id for c in comics]
    artists = _artists_for(session, ids)
    progress = _progress_for(session, device_id, ids)
    favs = _favorites_for(session, device_id, ids)
    return [
        ComicCardOut(
            id=c.id, title=c.title, cover_url=_img(c.cover_url), chapter_count=c.chapter_count,
            views=c.views, kind=c.kind, status=c.status, artists=artists.get(c.id, []),
            site_updated_at=c.site_updated_at, is_favorite=c.id in favs, progress=progress.get(c.id),
        )
        for c in comics
    ]


def _primary_source(session: Session, comic_id: uuid.UUID) -> ComicSource | None:
    """Wpis, z ktorego czytamy: najwiecej rozdzialow, przy remisie najstarszy."""
    return session.execute(
        select(ComicSource)
        .where(ComicSource.comic_id == comic_id, ComicSource.dead_at.is_(None))
        .order_by(ComicSource.chapter_count.desc(), ComicSource.first_seen_at)
        .limit(1)
    ).scalar_one_or_none()


# ---------------------------------------------------------------- lista i szczegoly


@router.get("/comics", response_model=ComicListOut)
def list_comics(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
    q: str | None = Query(default=None, description="Szukanie w tytule"),
    sort: str = Query(default="latest", description="latest | popular | title | added"),
    tag: str | None = Query(default=None, description="Slug tagu (gatunek, parodia, postac)"),
    artist: str | None = Query(default=None, description="Slug artysty"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=36, ge=1, le=100),
) -> ComicListOut:
    if sort not in _SORTS:
        raise HTTPException(status_code=400, detail=f"sort must be one of {sorted(_SORTS)}")
    base = select(Comic).where(Comic.chapter_count > 0)
    if q and q.strip():
        from app.normalize.text import normalize

        needle = normalize(q)
        if needle:
            base = base.where(Comic.title_normalized.ilike(f"%{needle}%"))
    if tag:
        base = base.where(exists().where(
            ComicTag.comic_id == Comic.id,
            ComicTag.tag_id == select(Tag.id).where(Tag.slug == tag).scalar_subquery(),
        ))
    if artist:
        base = base.where(exists().where(
            ComicArtistLink.comic_id == Comic.id,
            ComicArtistLink.artist_id == select(ComicArtist.id).where(ComicArtist.slug == artist).scalar_subquery(),
        ))
    hidden = _hidden_clauses(session, device_id)
    if hidden:
        base = base.where(*hidden)
    total = session.execute(select(func.count()).select_from(base.subquery())).scalar_one()
    order = {
        # Bez daty ze strony (nowy komiks z plakietka NEW sprzed poprawki parsera) liczy sie
        # data dodania, nie koniec listy.
        "latest": (func.coalesce(Comic.site_updated_at, Comic.created_at).desc(), Comic.created_at.desc()),
        "popular": (Comic.views.desc(), Comic.created_at.desc()),
        "title": (Comic.title_normalized.asc(),),
        "added": (Comic.created_at.desc(),),
    }[sort]
    comics = session.execute(
        base.order_by(*order, Comic.id).offset((page - 1) * per_page).limit(per_page)
    ).scalars().all()
    return ComicListOut(items=_cards(session, device_id, list(comics)), total=total, page=page, per_page=per_page)


@router.get("/comics/continue", response_model=list[ComicCardOut])
def continue_reading(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
    limit: int = Query(default=20, ge=1, le=100),
) -> list[ComicCardOut]:
    comics = session.execute(
        select(Comic)
        .join(ComicReadProgress, ComicReadProgress.comic_id == Comic.id)
        .where(ComicReadProgress.device_id == device_id, ComicReadProgress.finished.is_(False))
        .order_by(ComicReadProgress.last_read_at.desc())
        .limit(limit)
    ).scalars().all()
    return _cards(session, device_id, list(comics))


@router.get("/comics/tags", response_model=list[ComicTagCountOut])
def comic_tags(
    session: Annotated[Session, Depends(get_session)],
    kind: str = Query(default="genre", description="genre | tag | parody | character"),
    q: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[ComicTagCountOut]:
    if kind not in _TAG_KINDS:
        raise HTTPException(status_code=400, detail=f"kind must be one of {sorted(_TAG_KINDS)}")
    stmt = (
        select(Tag.slug, Tag.name, func.count().label("c"))
        .join(ComicTag, ComicTag.tag_id == Tag.id)
        .where(ComicTag.kind == kind)
        .group_by(Tag.slug, Tag.name)
        .order_by(func.count().desc(), Tag.name)
        .limit(limit)
    )
    if q and q.strip():
        stmt = stmt.where(Tag.name.ilike(f"%{q.strip()}%"))
    return [ComicTagCountOut(slug=s, name=n, count=c) for s, n, c in session.execute(stmt).all()]


@router.get("/comics/artists", response_model=list[ComicTagCountOut])
def comic_artists(
    session: Annotated[Session, Depends(get_session)],
    q: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
) -> list[ComicTagCountOut]:
    stmt = (
        select(ComicArtist.slug, ComicArtist.name, func.count().label("c"))
        .join(ComicArtistLink, ComicArtistLink.artist_id == ComicArtist.id)
        .group_by(ComicArtist.slug, ComicArtist.name)
        .order_by(func.count().desc(), ComicArtist.name)
        .limit(limit)
    )
    if q and q.strip():
        stmt = stmt.where(ComicArtist.name.ilike(f"%{q.strip()}%"))
    return [ComicTagCountOut(slug=s, name=n, count=c) for s, n, c in session.execute(stmt).all()]


@router.get("/comics/{comic_id}", response_model=ComicDetailOut)
def get_comic(
    comic_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> ComicDetailOut:
    comic = session.get(Comic, comic_id)
    if comic is None:
        raise HTTPException(status_code=404, detail="comic not found")
    card = _cards(session, device_id, [comic])[0]
    groups: dict[str, list[ComicNameOut]] = {k: [] for k in _TAG_KINDS}
    for slug, name, kind in session.execute(
        select(Tag.slug, Tag.name, ComicTag.kind)
        .join(ComicTag, ComicTag.tag_id == Tag.id)
        .where(ComicTag.comic_id == comic_id)
        .order_by(Tag.name)
    ).all():
        groups.setdefault(kind, []).append(ComicNameOut(slug=slug, name=name))
    primary = _primary_source(session, comic_id)
    chapters = []
    if primary is not None:
        chapters = [
            ComicChapterOut(
                id=ch.id, title=ch.title, position=ch.position, page_count=ch.page_count,
                released_at=ch.released_at.isoformat() if ch.released_at else None,
            )
            for ch in session.execute(
                select(ComicChapter).where(ComicChapter.source_id == primary.id).order_by(ComicChapter.position)
            ).scalars()
        ]
    sources = [
        ComicSourceOut(origin=s.origin, url=s.url, chapter_count=s.chapter_count)
        for s in session.execute(
            select(ComicSource).where(ComicSource.comic_id == comic_id, ComicSource.dead_at.is_(None))
        ).scalars()
    ]
    return ComicDetailOut(
        **card.model_dump(),
        description=comic.description,
        cover_full_url=_img(original_image(comic.cover_url)),
        genres=groups["genre"], tags=groups["tag"], parodies=groups["parody"], characters=groups["character"],
        chapters=chapters, sources=sources,
    )


@router.get("/comics/chapters/{chapter_id}/pages", response_model=ComicPagesOut)
def chapter_pages(
    chapter_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
) -> ComicPagesOut:
    chapter = session.get(ComicChapter, chapter_id)
    if chapter is None:
        raise HTTPException(status_code=404, detail="chapter not found")
    source = session.get(ComicSource, chapter.source_id)
    if not chapter.page_urls:
        url = chapter.url
        session.commit()  # polaczenie wraca do puli na czas pobierania strony
        site = site_for_url(url)
        if site is None:
            raise HTTPException(status_code=410, detail="site no longer supported")
        try:
            pages = site.fetch_chapter_pages(url)
        except ComicGone as e:
            raise HTTPException(status_code=410, detail="chapter removed on the site") from e
        except Exception as e:  # noqa: BLE001
            log.info("comics: strony rozdzialu %s: %s", url, e)
            raise HTTPException(status_code=503, detail="site did not answer, retry possible") from e
        if not pages:
            raise HTTPException(status_code=503, detail="no pages found, retry possible")
        chapter = session.get(ComicChapter, chapter_id)
        chapter.page_urls = pages
        chapter.page_count = len(pages)
        chapter.pages_fetched_at = datetime.now(UTC)
        session.commit()
    siblings = session.execute(
        select(ComicChapter.id, ComicChapter.position)
        .where(ComicChapter.source_id == chapter.source_id)
        .order_by(ComicChapter.position)
    ).all()
    ids = [s[0] for s in siblings]
    i = ids.index(chapter.id) if chapter.id in ids else -1
    return ComicPagesOut(
        comic_id=source.comic_id, chapter_id=chapter.id, title=chapter.title, position=chapter.position,
        pages=[_img(u) for u in (chapter.page_urls or [])],
        prev_chapter_id=ids[i - 1] if i > 0 else None,
        next_chapter_id=ids[i + 1] if 0 <= i < len(ids) - 1 else None,
    )


@router.post("/comics/{comic_id}/progress", response_model=ComicProgressOut)
def save_progress(
    comic_id: uuid.UUID,
    body: ComicProgressIn,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> ComicProgressOut:
    if session.get(Comic, comic_id) is None:
        raise HTTPException(status_code=404, detail="comic not found")
    now = datetime.now(UTC)
    values = dict(device_id=device_id, comic_id=comic_id, chapter_id=body.chapter_id,
                  page_index=max(0, body.page_index), finished=body.finished, last_read_at=now)
    session.execute(
        pg_insert(ComicReadProgress.__table__).values(**values).on_conflict_do_update(
            index_elements=["device_id", "comic_id"],
            set_={k: v for k, v in values.items() if k not in ("device_id", "comic_id")},
        )
    )
    session.commit()
    pos = session.execute(select(ComicChapter.position).where(ComicChapter.id == body.chapter_id)).scalar()
    return ComicProgressOut(chapter_id=body.chapter_id, chapter_position=pos, page_index=values["page_index"],
                            finished=body.finished, last_read_at=now)


# ---------------------------------------------------------------- ulubione


@router.get("/favorites/comics", response_model=list[ComicCardOut])
def list_favorite_comics(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> list[ComicCardOut]:
    comics = session.execute(
        select(Comic)
        .join(FavoriteComic, FavoriteComic.comic_id == Comic.id)
        .where(FavoriteComic.device_id == device_id)
        .order_by(FavoriteComic.created_at.desc())
    ).scalars().all()
    return _cards(session, device_id, list(comics))


@router.post("/favorites/comics/{comic_id}", status_code=204)
def add_favorite_comic(
    comic_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    if session.get(Comic, comic_id) is None:
        raise HTTPException(status_code=404, detail="comic not found")
    session.execute(
        pg_insert(FavoriteComic.__table__).values(device_id=device_id, comic_id=comic_id)
        .on_conflict_do_nothing(index_elements=["device_id", "comic_id"])
    )
    session.commit()


@router.delete("/favorites/comics/{comic_id}", status_code=204)
def remove_favorite_comic(
    comic_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    session.execute(
        FavoriteComic.__table__.delete().where(
            FavoriteComic.device_id == device_id, FavoriteComic.comic_id == comic_id
        )
    )
    session.commit()
