"""Usunieta kolumna external_records.raw.

Kod czytal tylko raw_hash, a surowe payloady zajmowaly 8,3 GB (TPDB 4,5, tuby 3,3,
StashDB 0,5; probka 2026-10-25). Miejsce na dysku wraca dopiero po VACUUM FULL tabeli.

Revision ID: 0058_drop_external_records_raw
Revises: 0057_drop_unused_scene_indexes
Create Date: 2026-10-25
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0058_drop_external_records_raw"
down_revision: str | None = "0057_drop_unused_scene_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("external_records", "raw")


def downgrade() -> None:
    op.add_column(
        "external_records",
        sa.Column("raw", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )
