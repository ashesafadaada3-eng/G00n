"""content_filter_movies: filmy chowane przez filtr 'lgbt', liczone w tle (app/content_filters.py).

Filtr na liscie filmow sprawdzal tagi, obsade i studio kazdego filmu, a planer wybieral
przejscie po calych 1,3 mln movie_tags: 1,8 s zamiast 0,15 s na strone (20.11.2026). Filmow
z grupy jest ok. 6,5 tys., wiec lista ich id siedzi w malej tabeli odswiezanej co godzine.

Revision ID: 0065_content_filter_movies
Revises: 0064_dead_thumbnails
Create Date: 2026-11-20
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0065_content_filter_movies"
down_revision: str | None = "0064_dead_thumbnails"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_filter_movies",
        sa.Column("name", sa.String(32), primary_key=True),
        sa.Column("movie_id", UUID(as_uuid=True), primary_key=True),
    )


def downgrade() -> None:
    op.drop_table("content_filter_movies")
