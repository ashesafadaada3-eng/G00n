"""Indeks pod czlon "ma kanon" w odsiewie stub-scen.

`stub_exclusion_clause` pyta, czy scena ma wpis z TPDB albo StashDB. To podzapytanie leci
dla kazdego kandydata KAZDEJ listy scen, a `ix_scene_external_refs_scene_id` zna tylko
`scene_id`, wiec `source_id` trzeba bylo dociagnac z heapu: jeden losowy odczyt na wpis,
przy 5,1 mln wierszy i 2,2 GB tabeli.

Z `(scene_id, source_id)` to samo podzapytanie idzie Index Only Scanem. Pomiar na
produkcji 2026-09-16 (sort=title + origin=hqporner, strona 5, 16 tys. wywolan tego
podzapytania): Heap Fetches 16 191 -> 1241.

Razem ze zmiana kolejnosci OR w `stub_exclusion_clause` (tanszy czlon "ma performera"
przed drozszym "ma kanon") to zapytanie czyta 251 tys. blokow zamiast 294 tys., a na
rozgrzanym cache trwa 305 ms zamiast 371 ms (mediana z 3 rund z rotowana kolejnoscia).
Zysk jest skromny i ograniczony do list, gdzie kandydatow sa dziesiatki tysiecy; na
glownym feedzie to podzapytanie leci kilka razy na strone i zmiany nie widac.

Uwaga do pomiarow: pierwsze wykonanie tego zapytania na zimnym cache trwa 3-5 s i tak
zostaje, bo trzeba dotknac ~2 GB. Wariant puszczany jako pierwszy wychodzi przez to
kilkanascie razy wolniej, co przy pierwszym podejsciu dalo falszywe "10x szybciej".

`ix_scene_external_refs_scene_id` zostaje na razie, mimo ze jest prefiksem tego indeksu.
Osobna decyzja, tak jak przy 0040.

CONCURRENTLY w autocommit_block, jak w 0035, 0038 i 0039. Nieudany CONCURRENTLY zostawia
indeks INVALID; wtedy DROP INDEX i ponownie.

Revision ID: 0041_scene_ext_refs_scene_source
Revises: 0040_drop_scenes_title_norm_idx
Create Date: 2026-09-16
"""
from __future__ import annotations

from alembic import op

revision = "0041_scene_ext_refs_scene_source"
down_revision: str | None = "0040_drop_scenes_title_norm_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_scene_external_refs_scene_source "
            "ON scene_external_refs (scene_id, source_id)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_scene_external_refs_scene_source")
