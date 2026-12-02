"""Lista "Watch later" (zgloszenie cbbd8835): kiedy pozycja schodzi z listy i czy lista
jedzie z kodem synchronizacji oraz przy scalaniu duplikatow."""
from __future__ import annotations

import inspect

import pytest

from app.api import me
from app.api.watch import ProgressIn, finished_now, watched_to_end
from app.models.base import Base
from app.resolve import movie_merge, scene_merge


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # Otwarcie sceny wysyla pozycje 0: nie zdejmuje, nawet gdy w bazie jest "obejrzane".
        (ProgressIn(position_sec=0, duration_sec=1800), False),
        (ProgressIn(position_sec=0), False),
        (ProgressIn(position_sec=1000, duration_sec=1800), False),
        (ProgressIn(position_sec=1710, duration_sec=1800), True),
        (ProgressIn(position_sec=1800, duration_sec=1800), True),
        (ProgressIn(position_sec=500, duration_sec=None), False),
        (ProgressIn(position_sec=500, duration_sec=0), False),
        (ProgressIn(position_sec=10, finished=True), True),
    ],
)
def test_finished_now(body: ProgressIn, expected: bool) -> None:
    assert finished_now(body) is expected


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        # Apka wysyla finished=True juz po 30 s (przyciemniony kafelek): to nie koniec filmu.
        (ProgressIn(position_sec=53, duration_sec=5839, finished=True), False),
        (ProgressIn(position_sec=10, finished=True), False),
        (ProgressIn(position_sec=0, duration_sec=1800), False),
        (ProgressIn(position_sec=1710, duration_sec=1800, finished=True), True),
        (ProgressIn(position_sec=1800, duration_sec=1800), True),
        # Dlugosc 1 s w bazie: ping otwarcia z pozycja 0 nie jest obejrzeniem do konca.
        (ProgressIn(position_sec=0, duration_sec=1), False),
        (ProgressIn(position_sec=1, duration_sec=1), True),
    ],
)
def test_watched_to_end_ignores_seen_flag(body: ProgressIn, expected: bool) -> None:
    assert watched_to_end(body) is expected


def test_tables_cascade_with_scene_and_movie() -> None:
    for table, col, target in (
        ("watch_later_scenes", "scene_id", "scenes"),
        ("watch_later_movies", "movie_id", "movies"),
    ):
        t = Base.metadata.tables[table]
        (fk,) = t.c[col].foreign_keys
        assert fk.column.table.name == target
        assert fk.ondelete == "CASCADE"
        assert {c.name for c in t.primary_key} == {"device_id", col}


def test_sync_code_copies_watch_later() -> None:
    assert ("watch_later_scenes", "scene_id") in me._COPY_TABLES
    assert ("watch_later_movies", "movie_id") in me._COPY_TABLES


def test_merge_moves_watch_later() -> None:
    assert "watch_later_scenes" in inspect.getsource(scene_merge._move_user_data)
    assert "watch_later_movies" in inspect.getsource(movie_merge._move_user_data)


def test_routes_registered() -> None:
    from app.main import app

    # app.routes trzyma od nowszego FastAPI dolaczone routery jako _IncludedRouter bez
    # sciezek, wiec liczymy z openapi.
    paths = {(m.upper(), p) for p, ops in app.openapi()["paths"].items() for m in ops}
    for item in (
        ("GET", "/watch-later"),
        ("POST", "/watch-later/scenes/{scene_id}"),
        ("DELETE", "/watch-later/scenes/{scene_id}"),
        ("POST", "/watch-later/movies/{movie_id}"),
        ("DELETE", "/watch-later/movies/{movie_id}"),
    ):
        assert item in paths
