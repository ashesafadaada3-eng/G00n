"""Usuwa ix_scenes_title_normalized, zastapiony prefiksem indeksu z 0039.

`ix_scenes_title_created_id_desc (title_normalized, created_at DESC, id DESC)` zaczyna sie
od tej samej kolumny, wiec obsluguje wszystko, co obslugiwal stary indeks: lookupy
`title_normalized = X` z resolvera (`scene_match.blocking_candidates`,
`scene_resolver` przy trybie agregatora) i skanowanie zakresu przy sortowaniu po tytule.
Trzymanie obu to 367 MB na dysku i jeden indeks wiecej do utrzymania przy kazdym zapisie
do `scenes`, a ingest pisze do tej tabeli caly czas.

Sprawdzone na produkcji 2026-09-16 przez `BEGIN; DROP INDEX ...; EXPLAIN ANALYZE ...;
ROLLBACK;`, zeby zobaczyc wybor planera bez starego indeksu:

  exact title lookup          Index Scan ix_scenes_title_normalized  1,76 ms
                           -> Index Scan ix_scenes_title_created_id_desc  0,05 ms
  OR studio + exact title     Bitmap Index Scan, ten sam ksztalt planu

W wariancie z OR planer i tak siegal juz po nowy indeks, jeszcze zanim stary znikl.

CONCURRENTLY w autocommit_block: DROP bez CONCURRENTLY bierze ACCESS EXCLUSIVE i zatrzymuje
ingest na czas operacji.

Revision ID: 0040_drop_scenes_title_norm_idx
Revises: 0039_scenes_title_created_id_idx
Create Date: 2026-09-16
"""
from __future__ import annotations

from alembic import op

revision = "0040_drop_scenes_title_norm_idx"
down_revision: str | None = "0039_scenes_title_created_id_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_scenes_title_normalized")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_scenes_title_normalized "
            "ON scenes (title_normalized)"
        )
