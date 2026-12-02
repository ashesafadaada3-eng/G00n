"""content_filters: gotowe filtry tresci per urzadzenie (np. 'lgbt').

Jeden przelacznik zamiast setek tagow na liscie ukrytych: tagi gay/bi/trans sa
rozdrobnione (ok. 1600 wariantow w 11.2026, codziennie dochodza nowe), wiec filtr
dopasowuje je po wzorcu na serwerze (app/content_filters.py). Zgloszenia 86a9ec72 i
285df87e.

Revision ID: 0063_content_filters
Revises: 0062_playback_events_rank
Create Date: 2026-11-18
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0063_content_filters"
down_revision: str | None = "0062_playback_events_rank"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_filters",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("content_filters")
