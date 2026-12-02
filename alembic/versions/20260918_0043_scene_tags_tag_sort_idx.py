"""Indeks "najnowsze sceny danego tagu" (GOON-64, kolumna z 0042).

(tag_id, sort_date DESC, scene_id DESC): lista scen z jednym tagiem, sort=release_date,
idzie po tym indeksie od najnowszej i konczy po LIMIT, niezaleznie od wielkosci tagu.
Uzasadnienie i pomiary w 0042.

Zakladac DOPIERO po wypelnieniu `sort_date` (scripts/backfill_scene_tags_sort_date.py).
Z indeksem w trakcie wypelniania kazda z 23 mln aktualizacji dopisywalaby tez wpis tutaj.

`ix_scene_tags_tag_id_scene_id` zostaje na razie, choc nowy indeks ma ten sam prefiks.
Osobna decyzja, jak przy 0040.

CONCURRENTLY w autocommit_block, jak w 0035, 0038, 0039 i 0041. Nieudany CONCURRENTLY
zostawia indeks INVALID; wtedy DROP INDEX i ponownie.

Revision ID: 0043_scene_tags_tag_sort_idx
Revises: 0042_scene_tags_sort_date
Create Date: 2026-09-18
"""
from __future__ import annotations

from alembic import op

revision = "0043_scene_tags_tag_sort_idx"
down_revision: str | None = "0042_scene_tags_sort_date"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_scene_tags_tag_sort "
            "ON scene_tags (tag_id, sort_date DESC, scene_id DESC)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_scene_tags_tag_sort")
