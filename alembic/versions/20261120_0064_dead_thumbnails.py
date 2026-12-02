"""dead_thumbnails: miniatury, ktore u zrodla oddaly 404 (app/dead_thumbs.py).

Lista scen bierze miniature z pierwszego zrodla, a po scaleniu scen (albo gdy tuba skasuje
starszy upload) bywa to plik, ktorego juz nie ma: kafelek stal pusty (zgloszenie 9a5d2416,
20.11.2026; 148 odpowiedzi 404 z proxy miniatur w 30 minut). Proxy zapisuje taki adres, a
lista przy nastepnym pobraniu bierze miniature z innego zrodla sceny.

Revision ID: 0064_dead_thumbnails
Revises: 0063_content_filters
Create Date: 2026-11-20
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0064_dead_thumbnails"
down_revision: str | None = "0063_content_filters"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dead_thumbnails",
        sa.Column("url_hash", sa.String(32), primary_key=True),
        sa.Column("url", sa.String(2048), nullable=False),
        sa.Column("status", sa.SmallInteger(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("dead_thumbnails")
