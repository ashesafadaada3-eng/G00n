"""Liczniki tagow per wertykal (JAV, animacja), liczone w tle zamiast na kazde wejscie.

/tags?vertical=jav liczyl na zywo: sceny z zywym zrodlem JAV, ich scene_tags, GROUP BY,
i to dwa razy (licznik total i strona). Na rozgrzanym cache 1 s, na zimnym 17-24 s
(log API 2026-09-27, zakladka JAV w apce). Tabela (vertical, tag_id) zamiast kolumny
na `tags` na kazdy wertykal, zeby nowy wertykal nie wymagal migracji. Wypelnia ja
refresh_taxonomy_counts (co 3 h); dopoki dla wertykalu nie ma wierszy, API liczy po staremu.

Revision ID: 0047_tag_vertical_counts
Revises: 0046_scenes_title_stats
Create Date: 2026-09-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0047_tag_vertical_counts"
down_revision: str | None = "0046_scenes_title_stats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tag_vertical_counts",
        sa.Column("vertical", sa.String(32), nullable=False),
        sa.Column("tag_id", UUID(as_uuid=True), nullable=False),
        sa.Column("scene_count", sa.Integer, nullable=False),
        sa.PrimaryKeyConstraint("vertical", "tag_id", name="pk_tag_vertical_counts"),
        sa.ForeignKeyConstraint(
            ["tag_id"], ["tags.id"],
            name="fk_tag_vertical_counts_tag_id_tags",
            ondelete="CASCADE",
        ),
    )


def downgrade() -> None:
    op.drop_table("tag_vertical_counts")
