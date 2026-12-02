"""Limity czasu zadan workera."""
from __future__ import annotations

from app.scheduler import jobs


def test_pandamovies_gets_longer_movie_ingest_limit(monkeypatch):
    seen: dict[str, int | None] = {}
    monkeypatch.setattr(
        jobs, "get_movie_connectors", lambda: [("mangoporn", object), ("pandamovies", object)]
    )
    monkeypatch.setattr(
        jobs, "_run", lambda fn, *, label, timeout_sec, **_: seen.update({label: timeout_sec})
    )
    jobs._job_movie_ingest()
    assert seen == {"movie-ingest mangoporn": 360, "movie-ingest pandamovies": 900}


def test_movie_timeout_overrides_name_real_connectors():
    from app.connectors import get_movie_connectors

    names = {name for name, _ in get_movie_connectors()}
    assert set(jobs._MOVIE_INGEST_TIMEOUT_OVERRIDE_SEC) <= names


def test_worker_db_pool_covers_scheduler_threads():
    """GOON-CA 27.11.2026: 20 watkow harmonogramu na pule 5 + 10, import filmow czekal
    30 s na polaczenie. Pula workera z docker-compose musi miec zapas ponad watki."""
    from pathlib import Path

    import yaml

    compose = yaml.safe_load((Path(__file__).parent.parent / "docker-compose.yml").read_text("utf-8"))
    env = compose["services"]["worker"]["environment"]
    capacity = int(env["DB_POOL_SIZE"]) + int(env["DB_MAX_OVERFLOW"])
    assert capacity >= jobs.SCHEDULER_THREADS + 10
    assert "DB_POOL_SIZE" not in compose["services"]["api"]["environment"]


def test_db_pool_settings_reach_engine(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("DB_POOL_SIZE", "10")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "20")
    s = Settings()
    assert (s.db_pool_size, s.db_max_overflow) == (10, 20)

    from app.db import _settings, engine

    assert engine.pool.size() == _settings.db_pool_size
    assert engine.pool._max_overflow == _settings.db_max_overflow


def test_stashdb_gets_limit_above_slow_runs(monkeypatch):
    """GOON-A0: porcja 500+ scen ze StashDB mieli 40-75 min i nie jest zawieszeniem."""
    seen: dict[str, int | None] = {}
    monkeypatch.setattr(jobs, "StashDBConnector", lambda: object())
    monkeypatch.setattr(
        jobs, "_run", lambda fn, *, label, timeout_sec=jobs._JOB_TIMEOUT_SEC, **_: seen.update({label: timeout_sec})
    )
    jobs._job_stashdb()
    assert seen == {"stashdb": jobs._STASHDB_TIMEOUT_SEC}
    assert 75 * 60 < jobs._STASHDB_TIMEOUT_SEC <= 2 * 3600
