"""Watch history + continue watching.

Single-user. Mobile pingu POST /scenes/{id}/progress przy:
  - Klik Watch (position_sec=0), wciąga scenę do recent watch
  - Powrót z MX z ACTION_RESULT (gdy włączone EXTRA_RETURN_RESULT), z faktyczną pozycją

Continue watching rail na home: GET /watch/recent?limit=10 → top scen po last_played_at,
filtruje dead-finished (>=95% lub flag finished). Mobile pokazuje progress bar
(position_sec / duration_sec).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, desc, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.device import get_device_id
from app.api.scenes import _build_scenes_out_batch
from app.api.schemas import SceneOut
from app.auth import require_api_key
from app.db import get_session
from app.models.movie import Movie
from app.models.play_progress import MoviePlayProgress, ScenePlayProgress
from app.models.scene import Scene
from app.models.watch_later import WatchLaterMovie, WatchLaterScene

router = APIRouter(tags=["watch"], dependencies=[Depends(require_api_key)])


class ProgressIn(BaseModel):
    # Granice: liczba ponad int32 wywracala INSERT (500) zamiast 422 (przeglad kodu 2.11.2026).
    position_sec: int = Field(default=0, ge=0, le=10_000_000)
    duration_sec: int | None = Field(default=None, ge=0, le=10_000_000)
    finished: bool = False


class ProgressOut(BaseModel):
    scene_id: uuid.UUID
    position_sec: int
    duration_sec: int | None
    finished: bool
    last_played_at: datetime


def watched_to_end(body: ProgressIn) -> bool:
    """Czy ten zapis to obejrzenie do konca: pozycja od 95% dlugosci.

    Sama flaga `finished` sie tu nie liczy: apka wysyla ja juz po 30 s ogladania (znacznik
    "widziane" dla przyciemnionego kafelka), wiec do 1.12.2026 z "Watch later" schodzilo
    wszystko, co ktos zaczal ogladac. Liczone z samego zapytania, nie z wiersza: pozycja 0
    przy kolejnym otwarciu nie moze zdejmowac sceny ponownie dodanej do listy. Pozycja musi
    byc dodatnia: przy dlugosci 1 s w bazie (353 sceny 1.12.2026) 95% to 0 i samo otwarcie
    zdejmowalo scene.
    """
    return (
        bool(body.duration_sec)
        and body.duration_sec > 0
        and body.position_sec > 0
        and body.position_sec >= int(body.duration_sec * 0.95)
    )


def finished_now(body: ProgressIn) -> bool:
    """Flaga "obejrzane" w zapisie postepu: z apki (od 30 s ogladania) albo od 95% dlugosci."""
    return body.finished or watched_to_end(body)


def drop_finished(session: Session, model: type, key: dict, body: ProgressIn) -> None:
    """Obejrzane do konca schodzi z listy "Watch later" (zgloszenie cbbd8835)."""
    if not watched_to_end(body):
        return
    session.execute(delete(model).filter_by(**key))
    session.commit()


def _upsert_progress(session: Session, model: type, key: dict, body: ProgressIn):
    """Zapis postepu sceny albo filmu (`key`: device_id i id encji), zwraca zapisany wiersz.

    PG upsert, eliminuje race condition gdy mobile wysyła progress równolegle
    (np. 2 instancje playera lub auto-save + manual save). Wcześniej `get → add →
    commit` rzucało IntegrityError(pk_scene_play_progress) przy concurrent writes.
    """
    now = datetime.now(UTC)
    position_sec = max(0, body.position_sec)
    finished = finished_now(body)
    stmt = (
        pg_insert(model)
        .values(
            **key,
            position_sec=position_sec,
            duration_sec=body.duration_sec,
            finished=finished,
            last_played_at=now,
        )
        .on_conflict_do_update(
            index_elements=list(key),
            set_={
                # Pozycja 0 to znacznik startu (WebView, ekran sceny): nie kasuje zapisanej
                # pozycji, tylko odswieza date. "Obejrzane" zostaje na stale; cofa je DELETE
                # (przeglad kodu 2.11.2026: WebView zerowal postep po 20 min ogladania).
                "position_sec": model.position_sec if position_sec == 0 else position_sec,
                # duration_sec: zachowaj istniejący gdy body nie podaje
                "duration_sec": (
                    body.duration_sec
                    if body.duration_sec is not None
                    else model.duration_sec
                ),
                "finished": True if finished else model.finished,
                "last_played_at": now,
            },
        )
    )
    session.execute(stmt)
    session.commit()
    row = session.get(model, tuple(key.values()))
    assert row is not None
    return row


@router.post("/scenes/{scene_id}/progress", response_model=ProgressOut)
def upsert_progress(
    scene_id: uuid.UUID,
    body: ProgressIn,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> ProgressOut:
    if session.get(Scene, scene_id) is None:
        raise HTTPException(status_code=404, detail="scene not found")
    key = {"device_id": device_id, "scene_id": scene_id}
    row = _upsert_progress(session, ScenePlayProgress, key, body)
    drop_finished(session, WatchLaterScene, key, body)
    return ProgressOut(
        scene_id=scene_id,
        position_sec=row.position_sec,
        duration_sec=row.duration_sec,
        finished=row.finished,
        last_played_at=row.last_played_at,
    )


@router.delete(
    "/scenes/{scene_id}/progress",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_progress(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    row = session.get(ScenePlayProgress, (device_id, scene_id))
    if row is None:
        return
    session.delete(row)
    session.commit()


# ---- Movie progress (mirror scen) ------------------------------------------


class MovieProgressOut(BaseModel):
    movie_id: uuid.UUID
    position_sec: int
    duration_sec: int | None
    finished: bool
    last_played_at: datetime


@router.post("/movies/{movie_id}/progress", response_model=MovieProgressOut)
def upsert_movie_progress(
    movie_id: uuid.UUID,
    body: ProgressIn,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> MovieProgressOut:
    """Mirror upsert_progress dla filmów (bug-report b207ff17 2026-05-26,
    "przydałoby się oznaczenie filmów już obejrzanych")."""
    if session.get(Movie, movie_id) is None:
        raise HTTPException(status_code=404, detail="movie not found")
    key = {"device_id": device_id, "movie_id": movie_id}
    row = _upsert_progress(session, MoviePlayProgress, key, body)
    drop_finished(session, WatchLaterMovie, key, body)
    return MovieProgressOut(
        movie_id=movie_id,
        position_sec=row.position_sec,
        duration_sec=row.duration_sec,
        finished=row.finished,
        last_played_at=row.last_played_at,
    )


@router.delete(
    "/movies/{movie_id}/progress",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_movie_progress(
    movie_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    row = session.get(MoviePlayProgress, (device_id, movie_id))
    if row is None:
        return
    session.delete(row)
    session.commit()


class WatchEntry(BaseModel):
    scene: SceneOut
    position_sec: int
    duration_sec: int | None
    finished: bool
    last_played_at: datetime


class WatchListOut(BaseModel):
    items: list[WatchEntry]


@router.get("/watch/recent", response_model=WatchListOut)
def list_recent(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
    limit: int = Query(default=10, ge=1, le=50),
    include_finished: bool = Query(default=False),
) -> WatchListOut:
    """Top-N scen po last_played_at desc. Domyślnie pomija sceny finished
    (user nie chce widzieć już dograne w continue rail)."""
    stmt = (
        select(ScenePlayProgress, Scene)
        .join(Scene, Scene.id == ScenePlayProgress.scene_id)
        .where(ScenePlayProgress.device_id == device_id)
        .order_by(desc(ScenePlayProgress.last_played_at))
        .limit(limit)
    )
    if not include_finished:
        stmt = stmt.where(ScenePlayProgress.finished.is_(False))

    # Serializacja wsadowa jak w liscie scen: rail „Continue watching" leci przy kazdym
    # starcie apki, a pelny `_build_scene_out` robil 5-7 zapytan na scene (N+1 w Sentry,
    # 2026-09-14). Rail uzywa tytulu, miniatury i dlugosci, wiec wersja lekka wystarcza.
    rows = session.execute(stmt).all()
    outs = _build_scenes_out_batch(session, [scene for _, scene in rows], light=True, device_id=device_id)
    out_by_id = {o.id: o for o in outs}
    items: list[WatchEntry] = []
    for prog, scene in rows:
        scene_out = out_by_id.get(scene.id)
        if scene_out is None:
            continue
        items.append(
            WatchEntry(
                scene=scene_out,
                position_sec=prog.position_sec,
                duration_sec=prog.duration_sec,
                finished=prog.finished,
                last_played_at=prog.last_played_at,
            )
        )
    return WatchListOut(items=items)
