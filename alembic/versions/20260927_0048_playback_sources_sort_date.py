"""Data sortowania sceny powielona w playback_sources (lista scen jednego serwisu).

Ekran serwisu w apce (`/scenes?origin=tube:X&sort=release_date`) sortuje po dacie z
`scenes`, a filtruje po `playback_sources`. Dla serwisow, ktorych scen nie ma wsrod
najnowszych w katalogu (perverzija, hdporn.gg, tubepornclassic, yesporn), przejscie po
ix_scenes_effective_date_desc nie znajduje strony w 1 s, wiec API bierze wszystkie id
scen serwisu (20-115 tys.) i sortuje je po dacie. Na rozgrzanym cache 1-4 s, na zimnym
9-19 s (log API 2026-09-27, 39 wejsc w 3 h). Ten sam problem co przy tagach (0042).

`sort_date` = to samo wyrazenie co w 0042 i w `_effective_date_desc()`. Indeks
(origin, sort_date DESC, scene_id DESC) WHERE dead_at IS NULL z migracji 0049 daje od
razu najnowsze sceny serwisu.

Utrzymanie w bazie, bo do playback_sources pisze ingest, merge (przenosi zrodla miedzy
scenami) i skrypty:
  - BEFORE INSERT / UPDATE OF scene_id na playback_sources: data z wiersza sceny,
  - wyzwalacz scen z 0042 poprawia teraz tez zrodla tej sceny.

Kolumna nullable i bez DEFAULT, wiec ALTER jest natychmiastowy. Istniejace 4,4 mln
wierszy wypelnia scripts/backfill_playback_sort_date.py, dopiero potem indeks (0049)
i przelaczenie zapytania.

Revision ID: 0048_playback_sort_date
Revises: 0047_tag_vertical_counts
Create Date: 2026-09-27
"""
from __future__ import annotations

from alembic import op

revision = "0048_playback_sort_date"
down_revision: str | None = "0047_tag_vertical_counts"
branch_labels = None
depends_on = None

_SORT_DATE = "COALESCE({t}.release_date, ({t}.created_at AT TIME ZONE 'UTC')::date)"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE playback_sources ADD COLUMN IF NOT EXISTS sort_date date")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION playback_sources_fill_sort_date() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            SELECT {_SORT_DATE.format(t='s')} INTO NEW.sort_date
              FROM scenes s WHERE s.id = NEW.scene_id;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER trg_playback_sources_fill_sort_date
        BEFORE INSERT OR UPDATE OF scene_id ON playback_sources
        FOR EACH ROW EXECUTE FUNCTION playback_sources_fill_sort_date()
    """)
    # Ta sama funkcja co w 0042, z dopisanym playback_sources. Wyzwalacz na scenes
    # zostaje bez zmian.
    op.execute(f"""
        CREATE OR REPLACE FUNCTION scenes_propagate_sort_date() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE d date := {_SORT_DATE.format(t='NEW')};
        BEGIN
            UPDATE scene_tags SET sort_date = d
             WHERE scene_id = NEW.id AND sort_date IS DISTINCT FROM d;
            UPDATE playback_sources SET sort_date = d
             WHERE scene_id = NEW.id AND sort_date IS DISTINCT FROM d;
            RETURN NULL;
        END $$
    """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION scenes_propagate_sort_date() RETURNS trigger
        LANGUAGE plpgsql AS $$
        DECLARE d date := {_SORT_DATE.format(t='NEW')};
        BEGIN
            UPDATE scene_tags SET sort_date = d
             WHERE scene_id = NEW.id AND sort_date IS DISTINCT FROM d;
            RETURN NULL;
        END $$
    """)
    op.execute("DROP TRIGGER IF EXISTS trg_playback_sources_fill_sort_date ON playback_sources")
    op.execute("DROP FUNCTION IF EXISTS playback_sources_fill_sort_date()")
    op.execute("ALTER TABLE playback_sources DROP COLUMN IF EXISTS sort_date")
