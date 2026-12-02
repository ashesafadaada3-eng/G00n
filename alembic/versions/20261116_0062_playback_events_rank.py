"""playback_events: czas od tapniecia, hoster i indeks po urzadzeniu.

Ranking zrodel od najszybszego dla kazdego urzadzenia (prosba Jana 16.11.2026,
app/playback_rank.py): `total_ms` to czas od tapniecia w zrodlo do pierwszej klatki
(bez wyboru jakosci), `hoster` to host embedu, przez ktory poszlo odtwarzanie (przy
tubach osadzajacych playmogo, mixdrop i podobne origin go nie mowi). Indeks
(device_id, created_at) dla statystyk jednego urzadzenia przy kazdej scenie i filmie.

Revision ID: 0062_playback_events_rank
Revises: 0061_supporters
Create Date: 2026-11-16
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0062_playback_events_rank"
down_revision: str | None = "0061_supporters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("playback_events", sa.Column("total_ms", sa.Integer(), nullable=True))
    op.add_column("playback_events", sa.Column("hoster", sa.String(64), nullable=True))
    op.create_index(
        "ix_playback_events_device_created", "playback_events", ["device_id", "created_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_playback_events_device_created", table_name="playback_events")
    op.drop_column("playback_events", "hoster")
    op.drop_column("playback_events", "total_ms")
