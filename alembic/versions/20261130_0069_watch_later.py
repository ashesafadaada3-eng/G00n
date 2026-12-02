"""watch_later_scenes, watch_later_movies: lista "Watch later" per urzadzenie (30.11.2026).

Revision ID: 0069_watch_later
Revises: 0068_comics
Create Date: 2026-11-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0069_watch_later"
down_revision: str | None = "0068_comics"
branch_labels = None
depends_on = None


def _table(name: str, col: str, target: str) -> None:
    op.create_table(
        name,
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column(
            col,
            UUID(as_uuid=True),
            sa.ForeignKey(f"{target}.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    # Kaskada przy kasowaniu sceny albo filmu (dedup) szuka po samej encji, a klucz
    # glowny zaczyna sie od device_id.
    op.create_index(f"ix_{name}_{col}", name, [col])


def upgrade() -> None:
    _table("watch_later_scenes", "scene_id", "scenes")
    _table("watch_later_movies", "movie_id", "movies")


def downgrade() -> None:
    op.drop_table("watch_later_movies")
    op.drop_table("watch_later_scenes")
