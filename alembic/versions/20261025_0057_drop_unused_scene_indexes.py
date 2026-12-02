"""Usuniete indeksy scenes.slug i scenes.code.

Od poczatku bazy ani jednego uzycia (pg_stat_user_indexes.idx_scan = 0 na prodzie,
2026-10-25), kod nie filtruje po tych kolumnach. Razem 460 MB na dysku, ktorego brakowalo.

Revision ID: 0057_drop_unused_scene_indexes
Revises: 0056_browse_runs
Create Date: 2026-10-25
"""
from __future__ import annotations

from alembic import op

revision = "0057_drop_unused_scene_indexes"
down_revision: str | None = "0056_browse_runs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # CONCURRENTLY, zeby nie blokowac scenes za dlugimi zapytaniami; poza transakcja.
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_scenes_slug")
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_scenes_code")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_scenes_slug ON scenes (slug)")
        op.execute("CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_scenes_code ON scenes (code)")
