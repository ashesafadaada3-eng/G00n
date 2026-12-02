"""Wspierajacy: czlonkostwa, urzadzenia, kody i platnosci.

Status wspierajacego wisi na urzadzeniach (instancja bez kont), daje go kod albo oplacona
platnosc. Patrz app/models/supporter.py i app/api/supporter.py.

Revision ID: 0061_supporters
Revises: 0060_scene_tags_vacuum_inserts
Create Date: 2026-11-16
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0061_supporters"
down_revision: str | None = "0060_scene_tags_vacuum_inserts"
branch_labels = None
depends_on = None


def _ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "supporters",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lifetime", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("note", sa.Text, nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_table(
        "supporter_devices",
        sa.Column("device_id", sa.String(64), primary_key=True),
        sa.Column(
            "supporter_id",
            UUID(as_uuid=True),
            sa.ForeignKey("supporters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        _ts("linked_at"),
    )
    op.create_index("ix_supporter_devices_supporter", "supporter_devices", ["supporter_id"])
    op.create_table(
        "supporter_codes",
        sa.Column("code", sa.String(32), primary_key=True),
        sa.Column("days", sa.Integer, nullable=True),
        sa.Column("max_uses", sa.Integer, nullable=False, server_default="1"),
        sa.Column("used", sa.Integer, nullable=False, server_default="0"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("note", sa.Text, nullable=True),
        _ts("created_at"),
    )
    op.create_table(
        "supporter_redemptions",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "code",
            sa.String(32),
            sa.ForeignKey("supporter_codes.code", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "supporter_id",
            UUID(as_uuid=True),
            sa.ForeignKey("supporters.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("device_id", sa.String(64), nullable=False),
        _ts("created_at"),
        sa.UniqueConstraint("code", "supporter_id", name="uq_supporter_redemptions_code_supporter"),
    )
    op.create_table(
        "supporter_payments",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("device_id", sa.String(64), nullable=False),
        sa.Column("plan", sa.String(16), nullable=False),
        sa.Column("days", sa.Integer, nullable=True),
        sa.Column("amount_usd", sa.Numeric(10, 2), nullable=False),
        sa.Column("provider", sa.String(24), nullable=False),
        sa.Column("provider_ref", sa.String(64), nullable=True),
        sa.Column("status", sa.String(24), nullable=False, server_default="created"),
        sa.Column("pay_currency", sa.String(16), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw", JSONB, nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
    )
    op.create_index(
        "ix_supporter_payments_device", "supporter_payments", ["device_id", "created_at"]
    )
    op.create_index(
        "ix_supporter_payments_provider_ref", "supporter_payments", ["provider", "provider_ref"]
    )


def downgrade() -> None:
    op.drop_index("ix_supporter_payments_provider_ref", table_name="supporter_payments")
    op.drop_index("ix_supporter_payments_device", table_name="supporter_payments")
    op.drop_table("supporter_payments")
    op.drop_table("supporter_redemptions")
    op.drop_table("supporter_codes")
    op.drop_index("ix_supporter_devices_supporter", table_name="supporter_devices")
    op.drop_table("supporter_devices")
    op.drop_table("supporters")
