"""tags: functional index on alnum-normalized name (variant collapse)

Revision ID: 0028_tags_name_altkey_index
Revises: 0027_playback_event_error_detail
Create Date: 2026-07-21

`resolve_tag` zwija warianty pisowni tego samego tagu (case/spacja/myślnik/sklejenie
+ mojibake) do istniejącego kanonicznego po alnum-kluczu nazwy. Lookup potrzebuje
indeksu funkcyjnego, inaczej seq-scan po ~180k tagach przy każdym miss-slug.

Idempotentne (IF NOT EXISTS): prod dostaje indeks ręcznym CREATE INDEX CONCURRENTLY
(bez locka) zanim/gdy ta migracja powstaje; guard chroni przed re-runem.
"""
from collections.abc import Sequence

from alembic import op

revision: str = "0028_tags_name_altkey_index"
down_revision: str | None = "0027_playback_event_error_detail"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_tags_name_altkey "
        "ON tags (regexp_replace(lower(btrim(name)), '[^a-z0-9]', '', 'g'))"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_tags_name_altkey")
