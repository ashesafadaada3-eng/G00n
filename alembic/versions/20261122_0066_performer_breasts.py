"""performers: rozmiar biustu (cup_size, band_size, cup_rank, breast_type).

Filtr na liscie Performers po rozmiarze biustu (prosba Jana 22.11.2026). Dane z TPDB
(`extras.cupsize`, `fake_boobs`) i StashDB (`cup_size`, `band_size`, `breast_type`), opis
w app/normalize/breasts.py. `cup_rank` to przyblizona kolejnosc miseczek do filtra
przedzialami.

Revision ID: 0066_performer_breasts
Revises: 0065_content_filter_movies
Create Date: 2026-11-22
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0066_performer_breasts"
down_revision: str | None = "0065_content_filter_movies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("performers", sa.Column("cup_size", sa.String(4)))
    op.add_column("performers", sa.Column("band_size", sa.SmallInteger()))
    op.add_column("performers", sa.Column("cup_rank", sa.SmallInteger()))
    op.add_column("performers", sa.Column("breast_type", sa.String(8)))
    op.add_column("performers", sa.Column("breasts_checked_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("performers", "breasts_checked_at")
    op.drop_column("performers", "breast_type")
    op.drop_column("performers", "cup_rank")
    op.drop_column("performers", "band_size")
    op.drop_column("performers", "cup_size")
