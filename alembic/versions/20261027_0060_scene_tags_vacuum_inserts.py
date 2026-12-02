"""Czestszy autovacuum scene_tags po wstawieniach.

Prog 2% z 0045 przy 25 mln wierszy to ~500 tys. wstawien, czyli przebieg raz na tydzien.
Miedzy przebiegami nowe przypisania tagow siedza na stronach bez bitu widocznosci, a lista
scen z dwoma tagami (merge join po ix_scene_tags_tag_id_scene_id) sprawdzala sterte dla
20% wierszy: 111 tys. odczytow na jedno zapytanie, 7-9 s na zimnym cache (Sentry GOON-AB,
2026-10-27). Po recznym VACUUM: 0 odczytow sterty, 3,5 s na zimno. 0,5% to przebieg co
~130 tys. wstawien, a VACUUM pomija strony juz widoczne (pelny trwal 29 s).

Revision ID: 0060_scene_tags_vacuum_inserts
Revises: 0059_ingest_runs_label
Create Date: 2026-10-27
"""
from __future__ import annotations

from alembic import op

revision = "0060_scene_tags_vacuum_inserts"
down_revision: str | None = "0059_ingest_runs_label"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE scene_tags SET (autovacuum_vacuum_insert_scale_factor = 0.005)")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE scene_tags SET (autovacuum_vacuum_insert_scale_factor = 0.02)")
