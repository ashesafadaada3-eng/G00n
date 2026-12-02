"""GET /tags, /performers, /studios, listy taxonomies do filtrów na mobile.

Każdy endpoint wspiera:
  - q: substring search po name_normalized (trgm fallback ilike)
  - order: 'name' (alfabetycznie) | 'popular' lub 'scene_count' (po liczbie scen desc)
  - page/per_page

Zwraca też scene_count żeby UI pokazywał "(123)" przy każdym tagu/performerze/studio.
"""
from __future__ import annotations

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import Session

from app.auth import require_api_key
from app.db import get_session
from app.models.movie import Movie, MovieTag
from app.models.movie_playback_source import MoviePlaybackSource
from app.models.performer import Performer, PerformerAlias
from app.models.playback_source import PlaybackSource
from app.models.scene import ScenePerformer, SceneTag
from app.models.studio import Studio
from app.models.tag import Tag
from app.models.tag_vertical_count import TagVerticalCount
from app.normalize.breasts import CUP_BUCKETS
from app.verticals import VERTICALS


def _performer_name_patterns(q: str) -> list[str]:
    qn = " ".join(q.lower().split())
    pats = [f"%{qn}%"]
    words = qn.split(" ")
    if len(words) == 2:
        pats.append(f"%{words[1]} {words[0]}%")
    return pats


def _performer_name_rank(q: str):
    """0 = trafienie w nazwie, 1 = tylko w aliasie; sortujemy po tym przed liczba scen,
    inaczej "anna" dawalo na gorze duze nazwiska z aliasem "Adrianna"."""
    return case((or_(*[Performer.name_normalized.ilike(p) for p in _performer_name_patterns(q)]), 0), else_=1)


def _performer_name_clause(q: str):
    """Szukanie wykonawcy: podciag nazwy ALBO aliasu, a dla dwoch slow tez w odwrotnej
    kolejnosci. Zgloszenie 436121fb: "Takase Rina" (japonska kolejnosc) nie znajdowalo
    "Rina Takase" i wygladalo, jakby jej nie bylo. Obie kolumny maja indeksy trigramowe."""
    pats = _performer_name_patterns(q)
    return or_(
        *[Performer.name_normalized.ilike(p) for p in pats],
        exists(
            select(1).where(
                PerformerAlias.performer_id == Performer.id,
                or_(*[PerformerAlias.alias_normalized.ilike(p) for p in pats]),
            )
        ),
    )


def _total(session: Session, base) -> int:
    return session.execute(select(func.count()).select_from(base.subquery())).scalar_one()


def _vertical_scene_ids(vertical: str):
    """Podzapytanie: sceny z zywym zrodlem z originow wertykalu."""
    return (
        select(PlaybackSource.scene_id)
        .where(
            PlaybackSource.dead_at.is_(None),
            PlaybackSource.origin.in_(VERTICALS[vertical]),
        )
        .distinct()
        .subquery()
    )


log = logging.getLogger(__name__)

router = APIRouter(tags=["taxonomies"], dependencies=[Depends(require_api_key)])


# ---- Schemas ----------------------------------------------------------

class TagCount(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    slug: str
    scene_count: int = 0


class TagListOut(BaseModel):
    items: list[TagCount]
    total: int
    page: int
    per_page: int


class PerformerCount(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    canonical_name: str
    slug: str
    gender: str | None = None
    scene_count: int = 0
    cup_size: str | None = None
    band_size: int | None = None
    breast_type: str | None = None


class PerformerListOut(BaseModel):
    items: list[PerformerCount]
    total: int
    page: int
    per_page: int


class StudioCount(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    name: str
    slug: str
    network: str | None = None
    scene_count: int = 0


class StudioListOut(BaseModel):
    items: list[StudioCount]
    total: int
    page: int
    per_page: int


# ---- Endpoints --------------------------------------------------------


#: Najmniej scen, od ktorego tag pokazuje sie na listach z only_with_content (18.11.2026):
#: glowny feed 20 (zostaje ok. 8,4 tys. tagow), wertykaly i filmy maja mniejsze liczniki.
_LIST_MIN_SCENES = 20
_LIST_MIN_VERTICAL = 3
_LIST_MIN_MOVIES = 3


@router.get("/tags", response_model=TagListOut)
def list_tags(
    session: Annotated[Session, Depends(get_session)],
    q: str | None = Query(default=None),
    order: str = Query(default="popular", description="popular|name"),
    page: int = Query(default=1, ge=1),
    # Do 5000 dla listy A-Z w apce (wszystkie tagi z min_scenes naraz, grupowane po literach).
    per_page: int = Query(default=50, ge=1, le=5000),
    min_scenes: int | None = Query(
        default=None,
        ge=1,
        description="Tylko tagi z co najmniej tyloma scenami (lista A-Z w apce, 2026-11-02).",
    ),
    for_movies: bool = Query(
        default=False,
        description=(
            "True: zlicza wystąpienia tagu w movies (z live MoviePlaybackSource) "
            "zamiast w scenes. UI używa do filtrowania movie genres."
        ),
    ),
    only_with_content: bool = Query(
        default=False,
        description=(
            "True: ukrywa tagi z 0 wystąpieniami w wybranym typie (scenes/movies)."
            " Filtruje krótkie listy filtrów żeby nie pokazywać tagów-sierot."
        ),
    ),
    vertical: str | None = Query(
        default=None,
        description=(
            "Wertykał ('jav'/'animation'): licz i pokazuj TYLKO tagi jego scen. "
            "Brak → główny feed, bez tagów wertykałowych."
        ),
    ),
) -> TagListOut:
    if order not in ("popular", "scene_count", "name"):
        raise HTTPException(status_code=400, detail="order must be 'popular' or 'name'")

    # Listy do przegladania i filtrow (apka zawsze wysyla only_with_content) bez drobnicy:
    # z 333 tys. tagow 312 tys. ma mniej niz 5 scen, a w wyszukiwarce i filtrze trzeba bylo
    # sie przez nie przebijac (prosba Jana 18.11.2026). Tag zostaje w scenie i ma swoja
    # strone, znika tylko z list. Ekran ukrywania tagow nie wysyla only_with_content,
    # wiec tam da sie schowac kazdy.
    if only_with_content:
        floor = _LIST_MIN_MOVIES if for_movies else _LIST_MIN_VERTICAL if vertical in VERTICALS else _LIST_MIN_SCENES
        min_scenes = max(min_scenes or 0, floor)

    if for_movies:
        # Movie tag count, zliczamy tylko Movies z ≥1 live MoviePlaybackSource.
        # Tag-bez-żadnego-movie zwraca 0 (LEFT OUTER JOIN przez coalesce). Movies są
        # małe (~41k) więc live-aggregat OK; scenes path niżej używa denormalizacji.
        _movie_live = exists().where(
            and_(
                MoviePlaybackSource.movie_id == MovieTag.movie_id,
                MoviePlaybackSource.dead_at.is_(None),
            )
        )
        count_sub = (
            select(MovieTag.tag_id, func.count(MovieTag.movie_id).label("c"))
            .where(_movie_live)
            .group_by(MovieTag.tag_id)
            .subquery()
        )
        base = (
            select(Tag, func.coalesce(count_sub.c.c, 0).label("scene_count"))
            .outerjoin(count_sub, count_sub.c.tag_id == Tag.id)
        )
        if q:
            base = base.where(Tag.name.ilike(f"%{q}%"))
        if only_with_content:
            base = base.where(count_sub.c.tag_id.is_not(None))
        if min_scenes:
            base = base.where(func.coalesce(count_sub.c.c, 0) >= min_scenes)
        total = _total(session, base)
        if order in ("popular", "scene_count"):
            ordered = base.order_by(func.coalesce(count_sub.c.c, 0).desc(), Tag.name.asc())
        else:
            ordered = base.order_by(Tag.name.asc())
        rows = session.execute(
            ordered.offset((page - 1) * per_page).limit(per_page)
        ).all()
        items = [
            TagCount(id=t.id, name=t.name, slug=t.slug, scene_count=int(c))
            for t, c in rows
        ]
        return TagListOut(items=items, total=total, page=page, per_page=per_page)

    if vertical in VERTICALS:
        # Liczniki wertykału czytamy z tag_vertical_counts (refresh_taxonomy_counts co 3 h,
        # migracja 0047). Agregat na żywo trwał 1 s na rozgrzanym cache i 17-24 s na
        # zimnym (zakładka JAV, 2026-09-27). Zostaje jako zapas, gdy tabela jest jeszcze
        # pusta dla tego wertykału, np. zaraz po wdrożeniu.
        # Zdenormalizowany `Tag.scene_count` opisuje WYŁĄCZNIE główny feed.
        has_counts = session.execute(
            select(TagVerticalCount.tag_id).where(TagVerticalCount.vertical == vertical).limit(1)
        ).first()
        if has_counts:
            v_count = (
                select(TagVerticalCount.tag_id, TagVerticalCount.scene_count.label("c"))
                .where(TagVerticalCount.vertical == vertical)
                .subquery()
            )
        else:
            v_scenes = _vertical_scene_ids(vertical)
            v_count = (
                select(SceneTag.tag_id, func.count().label("c"))
                .join(v_scenes, v_scenes.c.scene_id == SceneTag.scene_id)
                .group_by(SceneTag.tag_id)
                .subquery()
            )
        base = (
            select(Tag, func.coalesce(v_count.c.c, 0).label("scene_count"))
            .outerjoin(v_count, v_count.c.tag_id == Tag.id)
        )
        if q:
            base = base.where(Tag.name.ilike(f"%{q}%"))
        # Tag spoza wertykału ma tu 0, więc `only_with_content` sam odsiewa zachodnie
        # słownictwo. Dla wertykału trzymamy to WŁĄCZONE zawsze: lista bez tego byłaby
        # w 99% tagami, których w tej sekcji nie ma czym wypełnić.
        base = base.where(v_count.c.tag_id.is_not(None))
        if min_scenes:
            base = base.where(v_count.c.c >= min_scenes)
        total = _total(session, base)
        if order in ("popular", "scene_count"):
            ordered = base.order_by(func.coalesce(v_count.c.c, 0).desc(), Tag.name.asc())
        else:
            ordered = base.order_by(Tag.name.asc())
        rows = session.execute(
            ordered.offset((page - 1) * per_page).limit(per_page)
        ).all()
        return TagListOut(
            items=[
                TagCount(id=t.id, name=t.name, slug=t.slug, scene_count=int(c))
                for t, c in rows
            ],
            total=total, page=page, per_page=per_page,
        )

    # Scenes path, czyta zdenormalizowany Tag.scene_count (refresh w tle przez
    # _job_refresh_taxonomy_counts). Wcześniej liczył agregat 6.3M scene_tags +
    # EXISTS playback per-request (~4.3s ×2). Patrz migracja 0019.
    base = select(Tag)
    if q:
        base = base.where(Tag.name.ilike(f"%{q}%"))
    if only_with_content:
        base = base.where(Tag.scene_count > 0)
    if min_scenes:
        base = base.where(Tag.scene_count >= min_scenes)

    total = _total(session, base)

    if order in ("popular", "scene_count"):
        ordered = base.order_by(Tag.scene_count.desc(), Tag.name.asc())
    else:
        ordered = base.order_by(Tag.name.asc())

    tags_page = session.execute(
        ordered.offset((page - 1) * per_page).limit(per_page)
    ).scalars().all()

    items = [
        TagCount(id=t.id, name=t.name, slug=t.slug, scene_count=t.scene_count)
        for t in tags_page
    ]
    return TagListOut(items=items, total=total, page=page, per_page=per_page)


def _breast_clauses(cup: str | None, breasts: str | None) -> list:
    """Filtr biustu (app/normalize/breasts.py). Nieznane klucze to 400, zeby literowka
    w apce nie dawala po cichu pelnej listy."""
    clauses = []
    if cup:
        keys = [k.strip().lower() for k in cup.split(",") if k.strip()]
        bad = [k for k in keys if k not in CUP_BUCKETS]
        if bad:
            raise HTTPException(status_code=400, detail=f"unknown cup bucket: {bad[0]}")
        if keys:
            clauses.append(or_(*(
                Performer.cup_rank.between(*CUP_BUCKETS[k]) for k in keys
            )))
    if breasts:
        if breasts not in ("natural", "fake"):
            raise HTTPException(status_code=400, detail="breasts must be 'natural' or 'fake'")
        clauses.append(Performer.breast_type == breasts)
    return clauses


@router.get("/performers", response_model=PerformerListOut)
def list_performers(
    session: Annotated[Session, Depends(get_session)],
    q: str | None = Query(default=None, description="substring po name_normalized"),
    order: str = Query(default="scene_count", description="scene_count|name"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=500),
    vertical: str | None = Query(
        default=None,
        description=(
            "Wertykał ('jav'): licz i pokazuj TYLKO obsadę jego scen. Brak → główny feed. "
            "Dla 'animation' zwraca pusto, bo animacja z definicji nie ma obsady."
        ),
    ),
    cup: str | None = Query(
        default=None,
        description="Przedzialy miseczek po przecinku: ab (AA-B), cd (C-D), ddf (DD-F), g (G+)",
    ),
    breasts: str | None = Query(default=None, description="natural | fake"),
) -> PerformerListOut:
    if order not in ("scene_count", "popular", "name"):
        raise HTTPException(status_code=400, detail="order must be 'scene_count' or 'name'")
    breast_clauses = _breast_clauses(cup, breasts)

    if vertical in VERTICALS:
        # Jak przy tagach: wertykał liczymy NA ŻYWO, bo `Performer.scene_count` z założenia
        # opisuje wyłącznie główny feed (job taxonomy_counts wyklucza originy wertykałowe).
        # Bez tego zakładka JAV pokazywała zachodnią obsadę, a jej własne 1392 nazwiska
        # miały licznik 0 i lądowały na końcu listy.
        #
        # Animacja NIE MA obsady i to nie jest brak danych, tylko wlasciwosc: dla postaci
        # rysowanych nie istnieje kanon (TPDB/StashDB ich nie maja), patrz app/verticals.py.
        # Zmierzone 2026-08-14: 12 698 scen animowanych, 0 performerów. Zapytanie odda
        # wiec pusto i tak ma byc; apka chowa tam ten przycisk.
        v_scenes = _vertical_scene_ids(vertical)
        v_count = (
            select(ScenePerformer.performer_id, func.count().label("c"))
            .join(v_scenes, v_scenes.c.scene_id == ScenePerformer.scene_id)
            .group_by(ScenePerformer.performer_id)
            .subquery()
        )
        base = (
            select(Performer, func.coalesce(v_count.c.c, 0).label("scene_count"))
            .join(v_count, v_count.c.performer_id == Performer.id)
        )
        if q:
            base = base.where(_performer_name_clause(q))
        if breast_clauses:
            base = base.where(*breast_clauses)
        total = _total(session, base)
        rank = [_performer_name_rank(q)] if q else []
        if order in ("scene_count", "popular"):
            ordered = base.order_by(*rank, v_count.c.c.desc(), Performer.canonical_name.asc())
        else:
            ordered = base.order_by(*rank, Performer.canonical_name.asc())
        rows = session.execute(
            ordered.offset((page - 1) * per_page).limit(per_page)
        ).all()
        return PerformerListOut(
            items=[
                PerformerCount(
                    id=p.id,
                    canonical_name=p.canonical_name,
                    slug=p.slug,
                    gender=p.gender.value if p.gender else None,
                    scene_count=int(c),
                    cup_size=p.cup_size,
                    band_size=p.band_size,
                    breast_type=p.breast_type,
                )
                for p, c in rows
            ],
            total=total, page=page, per_page=per_page,
        )

    # Czyta zdenormalizowany Performer.scene_count (refresh w tle). Wcześniej agregat
    # 3M scene_performers + EXISTS playback per-request. Patrz migracja 0019.
    base = select(Performer)
    if q:
        base = base.where(_performer_name_clause(q))
    if breast_clauses:
        base = base.where(*breast_clauses)

    total = _total(session, base)

    rank = [_performer_name_rank(q)] if q else []
    if order in ("scene_count", "popular"):
        ordered = base.order_by(
            *rank, Performer.scene_count.desc(), Performer.canonical_name.asc()
        )
    else:
        ordered = base.order_by(*rank, Performer.canonical_name.asc())

    perfs_page = session.execute(
        ordered.offset((page - 1) * per_page).limit(per_page)
    ).scalars().all()

    items = [
        PerformerCount(
            id=p.id,
            canonical_name=p.canonical_name,
            slug=p.slug,
            gender=p.gender.value if p.gender else None,
            scene_count=p.scene_count,
            cup_size=p.cup_size,
            band_size=p.band_size,
            breast_type=p.breast_type,
        )
        for p in perfs_page
    ]
    return PerformerListOut(items=items, total=total, page=page, per_page=per_page)


@router.get("/studios", response_model=StudioListOut)
def list_studios(
    session: Annotated[Session, Depends(get_session)],
    q: str | None = Query(default=None),
    order: str = Query(default="name", description="name|scene_count"),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=500),
    for_movies: bool = Query(
        default=False,
        description="True: zlicza tylko studia mające ≥1 movie z live playback.",
    ),
    only_with_content: bool = Query(
        default=False,
        description="True: ukrywa studia z 0 wystąpieniami w wybranym typie.",
    ),
) -> StudioListOut:
    if order not in ("name", "scene_count", "popular"):
        raise HTTPException(status_code=400, detail="order must be 'name' or 'scene_count'")

    if for_movies:
        # Movies małe (~41k), live aggregat OK. Scenes path niżej = denormalizacja.
        _movie_live = exists().where(
            and_(
                MoviePlaybackSource.movie_id == Movie.id,
                MoviePlaybackSource.dead_at.is_(None),
            )
        )
        count_sub = (
            select(Movie.studio_id, func.count(Movie.id).label("c"))
            .where(Movie.studio_id.is_not(None))
            .where(_movie_live)
            .group_by(Movie.studio_id)
            .subquery()
        )
        base = (
            select(Studio, func.coalesce(count_sub.c.c, 0).label("scene_count"))
            .outerjoin(count_sub, count_sub.c.studio_id == Studio.id)
        )
        if q:
            base = base.where(Studio.name.ilike(f"%{q}%"))
        if only_with_content:
            base = base.where(count_sub.c.studio_id.is_not(None))
        total = _total(session, base)
        if order in ("scene_count", "popular"):
            ordered = base.order_by(func.coalesce(count_sub.c.c, 0).desc(), Studio.name.asc())
        else:
            ordered = base.order_by(Studio.name_normalized.asc())
        rows = session.execute(
            ordered.offset((page - 1) * per_page).limit(per_page)
        ).all()
        items = [
            StudioCount(id=s.id, name=s.name, slug=s.slug, network=s.network, scene_count=int(c))
            for s, c in rows
        ]
        return StudioListOut(items=items, total=total, page=page, per_page=per_page)

    # Scenes path, czyta zdenormalizowany Studio.scene_count (refresh w tle).
    # Wcześniej agregat 1.69M scenes + EXISTS playback per-request. Patrz migracja 0019.
    base = select(Studio)
    if q:
        base = base.where(Studio.name.ilike(f"%{q}%"))
    if only_with_content:
        base = base.where(Studio.scene_count > 0)

    total = _total(session, base)

    if order in ("scene_count", "popular"):
        ordered = base.order_by(Studio.scene_count.desc(), Studio.name.asc())
    else:
        ordered = base.order_by(Studio.name_normalized.asc())

    studios_page = session.execute(
        ordered.offset((page - 1) * per_page).limit(per_page)
    ).scalars().all()

    items = [
        StudioCount(
            id=s.id,
            name=s.name,
            slug=s.slug,
            network=s.network,
            scene_count=s.scene_count,
        )
        for s in studios_page
    ]
    return StudioListOut(items=items, total=total, page=page, per_page=per_page)


# ---- Performer refresh on-demand --------------------------------------

class PerformerRefreshOut(BaseModel):
    performer_id: uuid.UUID
    canonical_name: str
    counters: dict[str, dict[str, int]]
    new_scenes: int
    last_searched_at: str | None
    # "started" = wyszukiwanie ruszyło w tle i sceny dopiszą się za chwilę. Pole doszło
    # przy przejściu na async (zgłoszenie 23c64a28); klient sprzed tej zmiany go nie
    # czyta i pokaże "0 new scenes", co jest znośne przez okno do publikacji OTA.
    status: str = "done"


@router.post("/performers/{performer_id}/refresh", response_model=PerformerRefreshOut)
def refresh_performer(
    performer_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
) -> PerformerRefreshOut:
    """On-demand search across all tubes dla pojedynczego performera. Startuje w TLE
    i odpowiada od razu (`status="started"`), a sceny dopisują się w miarę mielenia.

    Dlaczego nie synchronicznie, jak do 2026-08-26: search po ~25 tubach trwa dłużej,
    niż klient jest gotów czekać, i przy rozbudowanych performerach telefon zrywał
    połączenie. W logu zostawały starty `performer_driven` bez ANI JEDNEJ domkniętej
    odpowiedzi (Cassie Del Isla, 871 scen, 4 zerwane requesty), użytkownik widział
    "Refresh failed", klikał znowu i mieliliśmy to samo kilka razy równolegle
    (zgłoszenie 23c64a28 "Search more scenes button not working").

    Rate-guard bez zmian: refresh < 60s temu → 429. `last_searched_at` stawiamy PRZED
    startem wątku, więc guard chroni też przed dublowaniem samego startu.
    """
    from datetime import UTC as _UTC, datetime as _dt, timedelta as _td

    perf = session.get(Performer, performer_id)
    if perf is None:
        raise HTTPException(status_code=404, detail="performer not found")

    if perf.last_searched_at is not None:
        elapsed = _dt.now(_UTC) - perf.last_searched_at
        if elapsed < _td(seconds=60):
            raise HTTPException(
                status_code=429,
                detail=f"recently searched {int(elapsed.total_seconds())}s ago, try in a bit",
            )

    perf.last_searched_at = _dt.now(_UTC)
    perf.search_run_count = (perf.search_run_count or 0) + 1
    session.commit()
    name = perf.canonical_name
    searched_at = perf.last_searched_at.isoformat()

    def _run_in_background() -> None:
        # Własny import i własna obsługa błędów: wątek nie ma requestu, któremu mógłby
        # oddać wyjątek, a `run_performer_driven` otwiera sesje DB samodzielnie.
        try:
            from app.scheduler.performer_driven import run_performer_driven

            counters_obj = run_performer_driven(
                performer_ids=[performer_id],
                top_n=0,
                per_performer_limit=200,
            )
            new_total = sum(s.get("new", 0) for s in counters_obj.per_source.values())
            log.info("refresh-performer %s (%s): tlo skonczone, new=%d", performer_id, name, new_total)
        except Exception:
            log.exception("refresh-performer %s (%s): tlo padlo", performer_id, name)

    import threading

    threading.Thread(target=_run_in_background, name=f"perf-refresh-{performer_id}", daemon=True).start()

    return PerformerRefreshOut(
        performer_id=performer_id,
        canonical_name=name,
        counters={},
        new_scenes=0,
        last_searched_at=searched_at,
        status="started",
    )
