"""Strony feedu za pula: kursor od ostatniej kandydatki zamiast OFFSET (GOON-D9, 26.11.2026)."""
from __future__ import annotations

import random
import uuid
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import Column, MetaData, Table, create_engine, select
from sqlalchemy.dialects import postgresql

from app.api import scenes as sc
from app.models.scene import Scene


def _feed_order_key(row):
    _id, created, release = row
    # created_at DESC, release_date DESC NULLS LAST, id DESC
    return (-created.timestamp(), (1, 0) if release is None else (0, -release.toordinal()), -_id.int)


def _rows(n=120, seed=7):
    rnd = random.Random(seed)
    base = datetime(2026, 11, 4, 23, 40, 38, 605512, tzinfo=timezone.utc)
    # Malo roznych created_at: masowy ingest daje ten sam znacznik czasu dla wielu scen,
    # wiec remisy po created_at i po release_date musza rozstrzygac kolejne pola.
    stamps = [base - timedelta(seconds=s) for s in (0, 0, 1, 1, 1, 60, 3600)]
    releases = [None, None, date(2025, 1, 1), date(2025, 1, 1), date(2024, 6, 30)]
    return [
        (uuid.UUID(int=rnd.getrandbits(128)), rnd.choice(stamps), rnd.choice(releases)) for _ in range(n)
    ]


def test_feed_after_returns_exactly_the_scenes_after_the_cursor():
    rows = _rows()
    engine = create_engine("sqlite://")
    md = MetaData()
    table = Table(
        "scenes",
        md,
        Column("id", Scene.__table__.c.id.type, primary_key=True),
        Column("created_at", Scene.__table__.c.created_at.type),
        Column("release_date", Scene.__table__.c.release_date.type),
    )
    md.create_all(engine)
    expected = sorted(rows, key=_feed_order_key)
    with engine.begin() as conn:
        conn.execute(table.insert(), [{"id": i, "created_at": c, "release_date": r} for i, c, r in rows])
        ordered = select(Scene.id).order_by(
            Scene.created_at.desc(), Scene.release_date.desc().nullslast(), Scene.id.desc()
        )
        assert list(conn.execute(ordered).scalars()) == [r[0] for r in expected]
        for pos, (sid, created, release) in enumerate(expected):
            got = list(conn.execute(ordered.where(sc._feed_after(created, release, sid))).scalars())
            assert got == [r[0] for r in expected[pos + 1 :]], (pos, release)


def test_feed_after_keeps_created_at_as_index_range():
    # Bez osobnego created_at <= granica planer nie wyczyta zakresu z OR i idzie po indeksie
    # od najnowszej sceny calego katalogu.
    clause = sc._feed_after(datetime(2026, 11, 4, tzinfo=timezone.utc), None, uuid.uuid4())
    sql = str(select(Scene.id).where(clause).compile(dialect=postgresql.dialect()))
    assert "scenes.created_at <= " in sql
    assert "OFFSET" not in sql
