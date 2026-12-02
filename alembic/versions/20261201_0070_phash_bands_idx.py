"""Indeks GIN na kawalkach phasha: szukanie najblizszego phasha bez skanu calej tabeli.

`find_by_phash_within` liczyl odleglosc Hamminga do kazdego z 4,26 mln phashy (2,1 s na
zapytanie, 97% czasu zapisu nowej sceny StashDB, pomiar 1.12.2026). 64 bity dzielimy na
6 rozlacznych kawalkow (11, 11, 11, 11, 10, 10 bitow). Przy odleglosci do 5 bitow co
najmniej jeden kawalek musi byc identyczny (zasada szufladkowa), wiec wystarcza kandydaci
z tym samym kluczem w ktoryms kawalku, a tych jest ok. 16 tys. zamiast 4,26 mln.
Klucz = numer kawalka * 4096 + wartosc kawalka, zeby kawalki sie nie mieszaly.

Uklad kawalkow musi zgadzac sie z PHASH_BAND_MAX_HAMMING w app/resolve/scene_match.py.
CONCURRENTLY w autocommit_block; nieudany zostawia indeks INVALID, wtedy DROP INDEX i
ponownie.

Revision ID: 0070_phash_bands_idx
Revises: 0069_watch_later
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op

revision = "0070_phash_bands_idx"
down_revision: str | None = "0069_watch_later"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION phash_bands(v text) RETURNS int4[]
        LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
          SELECT ARRAY[
            substring(b from 1 for 11)::bit(11)::int,
            4096 + substring(b from 12 for 11)::bit(11)::int,
            8192 + substring(b from 23 for 11)::bit(11)::int,
            12288 + substring(b from 34 for 11)::bit(11)::int,
            16384 + substring(b from 45 for 10)::bit(10)::int,
            20480 + substring(b from 55 for 10)::bit(10)::int]
          FROM (SELECT ('x' || v)::bit(64) AS b) s
        $$
        """
    )
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_scene_fingerprints_phash_bands "
            "ON scene_fingerprints USING gin (phash_bands(value)) "
            "WHERE kind = 'phash' AND length(value) = 16"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_scene_fingerprints_phash_bands")
    op.execute("DROP FUNCTION IF EXISTS phash_bands(text)")
