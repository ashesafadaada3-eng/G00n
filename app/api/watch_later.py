"""Lista "Watch later" (zgloszenie cbbd8835, 24.11.2026): sceny i filmy odlozone na pozniej.

Endpointy:
  GET    /watch-later                      sceny i filmy z listy, najnowsze dodane pierwsze
  POST   /watch-later/scenes/{scene_id}    dodaj (idempotentne)
  DELETE /watch-later/scenes/{scene_id}    usun
  POST   /watch-later/movies/{movie_id}    dodaj (idempotentne)
  DELETE /watch-later/movies/{movie_id}    usun

Pozycja obejrzana do konca znika z listy sama (`drop_finished` w app/api/watch.py).
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.device import get_device_id
from app.api.favorites import _insert_once
from app.api.movies import _movies_to_out
from app.api.scenes import _build_scenes_out_batch
from app.api.schemas import MovieOut, SceneOut
from app.auth import require_api_key
from app.db import get_session
from app.models.movie import Movie
from app.models.scene import Scene
from app.models.watch_later import WatchLaterMovie, WatchLaterScene

router = APIRouter(
    prefix="/watch-later",
    tags=["watch-later"],
    dependencies=[Depends(require_api_key)],
)


class WatchLaterOut(BaseModel):
    scenes: list[SceneOut]
    movies: list[MovieOut]


class WatchLaterToggleOut(BaseModel):
    id: uuid.UUID
    saved: bool


@router.get("", response_model=WatchLaterOut)
def list_watch_later(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> WatchLaterOut:
    scenes = session.scalars(
        select(Scene)
        .join(WatchLaterScene, WatchLaterScene.scene_id == Scene.id)
        .where(WatchLaterScene.device_id == device_id)
        .order_by(WatchLaterScene.created_at.desc())
    ).all()
    movies = session.scalars(
        select(Movie)
        .join(WatchLaterMovie, WatchLaterMovie.movie_id == Movie.id)
        .where(WatchLaterMovie.device_id == device_id)
        .order_by(WatchLaterMovie.created_at.desc())
    ).all()
    return WatchLaterOut(
        scenes=_build_scenes_out_batch(session, list(scenes), light=True, device_id=device_id),
        movies=_movies_to_out(session, list(movies), device_id=device_id),
    )


@router.post(
    "/scenes/{scene_id}", response_model=WatchLaterToggleOut, status_code=status.HTTP_201_CREATED
)
def add_scene(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> WatchLaterToggleOut:
    if session.get(Scene, scene_id) is None:
        raise HTTPException(status_code=404, detail="scene not found")
    _insert_once(session, WatchLaterScene, device_id=device_id, scene_id=scene_id)
    return WatchLaterToggleOut(id=scene_id, saved=True)


@router.delete("/scenes/{scene_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_scene(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    session.execute(
        delete(WatchLaterScene).where(
            WatchLaterScene.device_id == device_id, WatchLaterScene.scene_id == scene_id
        )
    )
    session.commit()


@router.post(
    "/movies/{movie_id}", response_model=WatchLaterToggleOut, status_code=status.HTTP_201_CREATED
)
def add_movie(
    movie_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> WatchLaterToggleOut:
    if session.get(Movie, movie_id) is None:
        raise HTTPException(status_code=404, detail="movie not found")
    _insert_once(session, WatchLaterMovie, device_id=device_id, movie_id=movie_id)
    return WatchLaterToggleOut(id=movie_id, saved=True)


@router.delete("/movies/{movie_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_movie(
    movie_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    session.execute(
        delete(WatchLaterMovie).where(
            WatchLaterMovie.device_id == device_id, WatchLaterMovie.movie_id == movie_id
        )
    )
    session.commit()
