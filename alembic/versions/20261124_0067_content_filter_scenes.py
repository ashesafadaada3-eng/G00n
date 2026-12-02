"""content_filter_scenes: sceny chowane przez filtr 'lgbt', liczone w tle (app/content_filters.py).

Filtr na scenach sprawdzal kazda scene podzapytaniami z tablicami ok. 1700 tagow i 2600 osob.
Tablica na drugiej kolumnie klucza (scene_id, tag_id) to osobne wejscie w indeks na kazdy
element, wiec licznik "+N" w ulubionych (cala filmografia 295 aktorek, 268 tys. scen)
przekraczal 120 s i lista ulubionych dostawala 500 (GOON-D6, 24.11.2026). Scen z grupy jest
ok. 150 tys., wiec ich id siedza w tabeli przeliczanej co godzine przez workera; nowsze od
`scenes_at` w content_filter_state sprawdzamy dalej na zywo.

Revision ID: 0067_content_filter_scenes
Revises: 0066_performer_breasts
Create Date: 2026-11-24
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0067_content_filter_scenes"
down_revision: str | None = "0066_performer_breasts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_filter_scenes",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("scene_id", UUID(as_uuid=True), primary_key=True),
    )
    op.create_table(
        "content_filter_state",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("scenes_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("content_filter_state")
    op.drop_table("content_filter_scenes")
