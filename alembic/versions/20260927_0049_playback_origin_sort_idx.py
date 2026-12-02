"""Indeks "najnowsze sceny serwisu" (kolumna z 0048).

(origin, sort_date DESC, scene_id DESC) WHERE dead_at IS NULL: lista scen serwisu,
sort=release_date, idzie po tym indeksie od najnowszej i konczy po LIMIT, niezaleznie od
tego, gdzie w calym katalogu leza sceny serwisu. Uzasadnienie i pomiary w 0048.

Zakladac DOPIERO po wypelnieniu `sort_date` (scripts/backfill_playback_sort_date.py),
z tego samego powodu co 0043. CONCURRENTLY w autocommit_block; nieudany zostawia indeks
INVALID, wtedy DROP INDEX i ponownie.

Revision ID: 0049_playback_origin_sort_idx
Revises: 0048_playback_sort_date
Create Date: 2026-09-27
"""
from __future__ import annotations

from alembic import op

revision = "0049_playback_origin_sort_idx"
down_revision: str | None = "0048_playback_sort_date"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_playback_sources_origin_sort "
            "ON playback_sources (origin, sort_date DESC, scene_id DESC) WHERE dead_at IS NULL"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_playback_sources_origin_sort")
