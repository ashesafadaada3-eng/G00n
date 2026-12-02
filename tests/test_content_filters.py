"""Przelacznik "Hide gay, bi and trans scenes" (zgloszenia 86a9ec72 i 285df87e, 18.11.2026)."""
from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from app import content_filters as cf


@pytest.mark.parametrize(
    "slug",
    ["shemale", "trans", "trans-anal", "guy-fucks-trans", "ladyboy-masturbation", "tgirls", "ts",
     "gay", "gay-porn", "twink", "femboy", "sissy-training", "crossdressing", "futanari",
     "bisexual", "bisexual-male", "bi", "bisex", "t-girls"],
)
def test_lgbt_slugs(slug):
    assert cf.is_lgbt_slug(slug)


@pytest.mark.parametrize(
    "slug",
    ["transparent-clothing", "fit-girls", "lesbian", "bisexual-lesbian", "big-tits", "tits",
     "hot-girl", "biker", "gaysex", "stepsister", "", None],
)
def test_not_lgbt_slugs(slug):
    # Czlon musi stac sam miedzy myslnikami: "transparent" to nie "trans", "biker" to nie "bi".
    assert not cf.is_lgbt_slug(slug)


@pytest.mark.parametrize(
    "title, hidden",
    [
        ("stunning blonde shemale in pink lingerie plays with bi", True),
        ("hottest trans creampie compilation real life futanari", True),
        ("hot t girl fucks guy", True),
        ("ts foxxy rides", True),
        ("maisie lewis transforms into a slut", False),
        ("it s my stepsister", False),
        ("busty babe anal fuck", False),
        ("bisexual mmf threesome", True),
        ("hot queen got that ultra cock annalovesshemale", True),
        ("bigcockshemalegangbang paolla vieira", True),
        ("two hotgirls on the beach", False),
    ],
)
def test_lgbt_titles(title, hidden):
    # Sceny z tubow bez tagow: eporner "Stunning Blonde Shemale..." przechodzilo przez filtr tagow.
    assert cf.is_lgbt_title(title) is hidden


def test_clauses_use_one_array(monkeypatch):
    tags = [uuid.uuid4() for _ in range(1200)]
    perfs = [uuid.uuid4() for _ in range(3)]
    clauses = cf._live_clauses(cf.LgbtIds(tags, perfs, []))
    assert len(clauses) == 3
    sql = str(clauses[1].compile(dialect=postgresql.dialect()))
    # Jedna tablica w zapytaniu, nie 1200 parametrow (plany psycopg i dlugosc zapytania).
    assert "ANY" in sql and sql.count("%(") == 1


def test_unknown_filter_is_404():
    from app.api.blacklist import enable_filter

    with pytest.raises(HTTPException) as e:
        enable_filter("everything", session=None, device_id="d")
    assert e.value.status_code == 404



def test_clauses_compile_inside_join_on_same_tables(monkeypatch):
    # 19.11.2026: licznik "+N" w ulubionych laczy scene_performers, podzapytanie filtra
    # korelowalo sie z nim i zostawalo bez FROM (500 na /favorites u osob z filtrem).
    from sqlalchemy import select

    from app.models.favorite_performer import FavoritePerformer
    from app.models.scene import Scene, ScenePerformer, SceneTag

    ids = cf.LgbtIds([uuid.uuid4()], [uuid.uuid4()], [uuid.uuid4()])
    assert len(cf._live_clauses(ids)) == 4  # tytul, tagi, obsada, studia
    monkeypatch.setattr(cf, "lgbt_ids", lambda session: ids)
    monkeypatch.setattr(cf, "_scenes_since", lambda session: None)
    clauses = cf.lgbt_clauses(None)
    assert len(clauses) == 4  # przed pierwszym przeliczeniem tabeli wszystko na zywo
    for stmt in (
        select(ScenePerformer.performer_id)
        .select_from(FavoritePerformer)
        .join(ScenePerformer, ScenePerformer.performer_id == FavoritePerformer.performer_id)
        .join(Scene, Scene.id == ScenePerformer.scene_id)
        .where(*clauses),
        select(Scene.id).join(SceneTag, SceneTag.scene_id == Scene.id).where(*clauses),
    ):
        sql = str(stmt.compile(dialect=postgresql.dialect()))
        assert sql.count("FROM scene_performers AS") == 1 or "scene_tags AS" in sql


def test_movie_clauses_cover_tags_cast_studios_and_keep_studio_null(monkeypatch):
    # 20.11.2026: filtr tez na zakladce Movies; film bez studia nie moze wypasc (NULL = ANY).
    from sqlalchemy import select

    from app.models.movie import Movie, MovieTag

    monkeypatch.setattr(cf, "lgbt_ids", lambda session: cf.LgbtIds([uuid.uuid4()], [uuid.uuid4()], [uuid.uuid4()]))
    monkeypatch.setattr(cf, "_maybe_refresh_movies", lambda: None)
    clauses = cf.lgbt_movie_clauses(None)
    assert len(clauses) == 2  # lista z tabeli, studio
    sql = str(
        select(Movie.id).join(MovieTag, MovieTag.movie_id == Movie.id).where(*clauses).compile(dialect=postgresql.dialect())
    )
    assert "content_filter_movies" in sql
    assert "movies.studio_id IS NULL OR" in sql


def test_title_sql_uses_words_not_regex(monkeypatch):
    # 21.11.2026: wyrazenie regularne na tytule kosztowalo 50 us na wiersz, feed z filtrem
    # przechodzi po kilkudziesieciu tysiacach scen (GOON-4S).
    (title,) = cf._live_clauses(cf.LgbtIds([], [], []))
    sql = str(title.compile(dialect=postgresql.dialect()))
    assert "string_to_array" in sql and "&&" in sql and "LIKE ANY" in sql
    assert " ~ " not in sql
    raw = cf._title_sql("m.title_normalized")
    assert set(cf._title_params()) == {"title_words", "title_glued", "title_phrases"}
    assert all(f":{k}" in raw for k in cf._title_params())


def test_title_phrase_needs_word_boundaries():
    assert cf.is_lgbt_title("t girl")
    assert cf.is_lgbt_title("hot t girls party")
    assert not cf.is_lgbt_title("tit girl")
    assert not cf.is_lgbt_title("hot girls")


def test_scene_clauses_use_table_and_check_only_title_of_new_scenes(monkeypatch):
    # 24.11.2026, GOON-D6: tablice 1700 tagow i 2600 osob w podzapytaniu po kazdej scenie
    # filmografii ulubionych (268 tys. scen) przekraczaly 120 s, a te same podzapytania w OR dla
    # nowych scen psuly plan (140 s). Stare sceny z tabeli, na zywo tylko tytul nowych.
    from datetime import UTC, datetime

    from sqlalchemy import select

    from app.models.scene import Scene

    ids = cf.LgbtIds([uuid.uuid4() for _ in range(5)], [uuid.uuid4()], [uuid.uuid4()])
    monkeypatch.setattr(cf, "lgbt_ids", lambda session: ids)
    monkeypatch.setattr(cf, "_scenes_since", lambda session: datetime(2026, 11, 24, tzinfo=UTC))
    table_clause, recent = cf.lgbt_clauses(None)
    sql = str(select(Scene.id).where(table_clause, recent).compile(dialect=postgresql.dialect()))
    assert "content_filter_scenes" in sql
    assert "scenes.created_at < %(created_at_1)s" in sql and "string_to_array" in sql
    assert "scene_tags" not in sql and "scene_performers" not in sql and "uuid" not in sql.lower()


def test_scenes_since_falls_back_when_table_missing(monkeypatch):
    from sqlalchemy.exc import ProgrammingError

    class _S:
        def begin_nested(self):
            import contextlib

            return contextlib.nullcontext()

        def execute(self, *a, **k):
            raise ProgrammingError("SELECT", {}, Exception("relation content_filter_state does not exist"))

    monkeypatch.setitem(cf._scene_state, "at", 0.0)
    assert cf._scenes_since(_S()) is None
    monkeypatch.setitem(cf._scene_state, "at", 0.0)


class _Recorder:
    def __init__(self, since):
        self.since = since
        self.calls: list = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params or {}))
        since = self.since

        class _R:
            rowcount = 3

            def scalar_one(self):
                return 7

            def scalar_one_or_none(self):
                return since

        return _R()

    def commit(self):
        self.calls.append(("COMMIT", {}))


def test_refresh_scene_table_full_and_incremental(monkeypatch):
    from datetime import UTC, datetime

    ids = cf.LgbtIds([uuid.uuid4()], [uuid.uuid4()], [])
    monkeypatch.setattr(cf, "_load_ids", lambda session: ids)
    monkeypatch.setattr(cf, "lgbt_ids", lambda session: ids)
    monkeypatch.setattr(cf, "_store", lambda ids: None)

    # Bez granicy (pierwsze przeliczenie): calosc z kasowaniem tego, co wypadlo z grupy.
    s = _Recorder(None)
    assert cf.refresh_scene_table(s) == 7
    sqls = [c[0] for c in s.calls]
    assert "pg_advisory_xact_lock" in sqls[0]
    build = next(c for c in s.calls if "CREATE TEMP TABLE _cfs" in c[0])
    assert all(t in build[0] for t in ("scene_tags", "scene_performers", "studio_id", "string_to_array"))
    assert set(cf._title_params()) <= set(build[1])
    assert any(q.startswith("DELETE FROM content_filter_scenes") for q in sqls)
    assert any("content_filter_state" in q and "now()" in q for q in sqls)
    assert sqls[-1] == "COMMIT"

    # Z granica: tylko sceny od niej, bez kasowania.
    since = datetime(2026, 11, 24, tzinfo=UTC)
    s = _Recorder(since)
    assert cf.refresh_scene_table(s) == 3
    sqls = [c[0] for c in s.calls]
    assert not any("_cfs" in q or q.startswith("DELETE") for q in sqls)
    inc = next(c for c in s.calls if "s.created_at >= :since" in c[0])
    assert inc[1]["since"] == since and "scene_tags" in inc[0] and "scene_performers" in inc[0]
    # full=True przelicza calosc mimo granicy.
    s = _Recorder(since)
    cf.refresh_scene_table(s, full=True)
    assert any("CREATE TEMP TABLE _cfs" in c[0] for c in s.calls)
