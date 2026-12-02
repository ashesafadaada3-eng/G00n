"""indeksy pod listowanie scen jednego serwisu sortowane po dacie premiery

Zgłoszenie 4cccc70f: „po kliknięciu sxyprn na liście sites sceny ładują się po ok
18 sekundach". Odtworzone co do sekundy: `/scenes?origin=tube:sxyprncom&
sort=release_date` schodziło 19,23 s, a to samo z `sort=created_at` 0,08 s.

Powód: ekran serwisu sortuje po dacie premiery, czyli
`release_date DESC NULLS LAST, created_at DESC, id DESC`. Istniejący
`ix_scenes_release_date` jest ROSNĄCY, więc czytany od tyłu daje NULL-e na
początku, a nie na końcu, i nie obsługuje tego układu ani dwóch kluczy
rozstrzygających. Bez pasującego indeksu planner leciał pełnym skanem `scenes`
(3,9 mln) i `playback_sources` (3,7 mln), sortował całość i dopiero brał 25 wierszy.

Z pasującym indeksem strumieniuje sceny już w docelowej kolejności i zatrzymuje się
po 25 trafieniach. Po założeniu na produkcji: sxyprn 19,23 s → 0,11 s,
hqporner 7,99 s → 0,87 s.

Drugi indeks (`origin`, `scene_id`) obsługuje wyszukanie źródeł jednego serwisu.
Na `playback_sources` nie było ŻADNEGO indeksu po originie.

`IF NOT EXISTS`, bo na produkcji oba założono od razu (CONCURRENTLY, żeby nie
blokować ruchu). Tu chodzi o to, by świeża instalacja miała to samo.

Revision ID: 0032_origin_release_idx
Revises: 0031_duration_backfill
Create Date: 2026-08-20
"""
from __future__ import annotations

from alembic import op

revision: str = "0032_origin_release_idx"
down_revision: str | None = "0031_duration_backfill"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_scenes_release_created_id_desc "
        "ON scenes (release_date DESC NULLS LAST, created_at DESC, id DESC)"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_playback_sources_origin_live "
        "ON playback_sources (origin, scene_id) WHERE dead_at IS NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_playback_sources_origin_live")
    op.execute("DROP INDEX IF EXISTS ix_scenes_release_created_id_desc")
