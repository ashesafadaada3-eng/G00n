"""Data sortowania sceny powielona w scene_tags (GOON-64).

Lista "scen z tagiem X od najnowszych" (ekran tagu w apce, 200 scen) sortuje po dacie z
`scenes`, a filtruje po `scene_tags`. Zaden indeks nie laczy tych dwoch rzeczy, wiec
Postgres idzie po `ix_scenes_effective_date_desc` od najnowszej sceny i kazda sprawdza, czy
ma tag. Dla tagow sredniej wielkosci to dziesiatki tysiecy sprawdzen: `rough-sex` (41,5 tys.
scen) przegladal 46 tys. scen, zeby znalezc 201, czyli ~460 tys. blokow. 0,5 s na rozgrzanym
cache, 7-15 s na zimnym (Sentry GOON-64, pomiar 2026-09-18). Male tagi planer odwraca (od
tagu), duze znajduja 201 scen po kilku tysiacach, wiec bola te posrodku.

Dwie przebudowy zapytania nie pomogly: kandydaci po tagu bez ciezkich filtrow dali ~2x na
`rough-sex`, a wymuszenie "najpierw tag" robilo z duzych tagow 22-30 s (hash join po calym
`scenes`). Cache nie ma sensu: 237 wejsc w 48 h na 168 roznych tagow.

Dlatego `sort_date` = COALESCE(release_date, created_at w UTC jako data), to samo wyrazenie
co `_effective_date_desc()` w app/api/scenes.py, trzymane tez przy tagu. Indeks (tag_id,
sort_date DESC, scene_id DESC) z migracji 0043 daje od razu najnowsze sceny danego tagu.

Utrzymanie w bazie, nie w aplikacji, bo do scene_tags pisze wiele sciezek (ingest, merge,
porzadki tagow, skrypty):
  - BEFORE INSERT / UPDATE OF scene_id na scene_tags: data z wiersza sceny,
  - AFTER UPDATE OF release_date, created_at na scenes: poprawia tagi tej sceny (scena
    dostaje date premiery z TPDB/StashDB, merge bierze wczesniejsze created_at).

Kolumna nullable i bez DEFAULT, wiec ALTER jest natychmiastowy. Istniejace 23 mln wierszy
wypelnia skrypt partiami w tle (scripts/backfill_scene_tags_sort_date.py), dopiero potem
indeks (0043) i przelaczenie zapytania. lock_timeout, bo ALTER czeka za kazdym dlugim
zapytaniem na scene_tags i w tym czasie blokuje wszystkie kolejne.

Revision ID: 0042_scene_tags_sort_date
Revises: 0041_scene_ext_refs_scene_source
Create Date: 2026-09-18
"""
from __future__ import annotations

from alembic import op

revision = "0042_scene_tags_sort_date"
down_revision: str | None = "0041_scene_ext_refs_scene_source"
branch_labels = None
depends_on = None

_SORT_DATE = "COALESCE({t}.release_date, ({t}.created_at AT TIME ZONE 'UTC')::date)"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("ALTER TABLE scene_tags ADD COLUMN IF NOT EXISTS sort_date date")
    op.execute(f"""
        CREATE OR REPLACE FUNCTION scene_tags_fill_sort_date() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            SELECT {_SORT_DATE.format(t='s')} INTO NEW.sort_date
              FROM scenes s WHERE s.id = NEW.scene_id;
            RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE TRIGGER trg_scene_tags_fill_sort_date
        BEFORE INSERT OR UPDATE OF scene_id ON scene_tags
        FOR EACH ROW EXECUTE FUNCTION scene_tags_fill_sort_date()
    """)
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
    op.execute("""
        CREATE TRIGGER trg_scenes_propagate_sort_date
        AFTER UPDATE OF release_date, created_at ON scenes
        FOR EACH ROW
        WHEN (OLD.release_date IS DISTINCT FROM NEW.release_date
              OR OLD.created_at IS DISTINCT FROM NEW.created_at)
        EXECUTE FUNCTION scenes_propagate_sort_date()
    """)


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("DROP TRIGGER IF EXISTS trg_scenes_propagate_sort_date ON scenes")
    op.execute("DROP TRIGGER IF EXISTS trg_scene_tags_fill_sort_date ON scene_tags")
    op.execute("DROP FUNCTION IF EXISTS scenes_propagate_sort_date()")
    op.execute("DROP FUNCTION IF EXISTS scene_tags_fill_sort_date()")
    op.execute("ALTER TABLE scene_tags DROP COLUMN IF EXISTS sort_date")
