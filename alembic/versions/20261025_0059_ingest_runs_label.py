"""ingest_runs.label zamiast osobnej tabeli browse_runs.

Wszystkie tuby to jedno zrodlo "tube-scraper", wiec ingest_runs nie mowilo, ktory serwis ile
dal, a listingi zapisywaly to drugi raz do browse_runs. Teraz kazdy przebieg ma etykiete
(np. "browse-latest:yespornvip", "performer-driven:direct:xnxxcom:<nazwa>") i watchdog
listingu czyta z ingest_runs. Ostatnie 60 h z browse_runs przechodzi do ingest_runs, zeby
watchdog nie byl slepy, zanim nazbiera wlasne przebiegi. Indeks po started_at dla okien
czasowych watchdogow i retencji (dotad pelny skan 2 mln wierszy).

Revision ID: 0059_ingest_runs_label
Revises: 0058_drop_external_records_raw
Create Date: 2026-10-25
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0059_ingest_runs_label"
down_revision: str | None = "0058_drop_external_records_raw"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ingest_runs", sa.Column("label", sa.String(200), nullable=True))
    op.execute(
        """
        INSERT INTO ingest_runs (id, source_id, started_at, finished_at, status,
                                 records_seen, records_new, records_updated, errors, label)
        SELECT b.id, s.id, b.started_at,
               b.started_at + make_interval(secs => coalesce(b.elapsed_s, 0)),
               (CASE WHEN b.failed THEN 'failed'
                     WHEN b.errors > 0 THEN 'partial'
                     ELSE 'success' END)::ingest_status,
               b.seen, b.new, b.updated,
               CASE WHEN b.note IS NOT NULL THEN jsonb_build_object('message', b.note) END,
               'browse-latest:' || b.sitetag
        FROM browse_runs b
        JOIN sources s ON s.name = 'tube-scraper'
        WHERE b.started_at > now() - interval '60 hours'
        """
    )
    op.drop_index("ix_browse_runs_sitetag_started", table_name="browse_runs")
    op.drop_table("browse_runs")
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_ingest_runs_started_at ON ingest_runs (started_at)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_ingest_runs_started_at")
    op.create_table(
        "browse_runs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("sitetag", sa.String(64), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("elapsed_s", sa.Float, nullable=True),
        sa.Column("seen", sa.Integer, nullable=False, server_default="0"),
        sa.Column("new", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated", sa.Integer, nullable=False, server_default="0"),
        sa.Column("skipped", sa.Integer, nullable=False, server_default="0"),
        sa.Column("errors", sa.Integer, nullable=False, server_default="0"),
        sa.Column("failed", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("note", sa.Text, nullable=True),
    )
    op.create_index("ix_browse_runs_sitetag_started", "browse_runs", ["sitetag", "started_at"])
    op.drop_column("ingest_runs", "label")
