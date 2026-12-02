"""Klauzule blacklist po triage'u Sentry 21.11.2026 (GOON-4S)."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.api import scenes as sc
from app.models.scene import Scene


def _sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect()))


def _kinds(monkeypatch, *kinds):
    monkeypatch.setattr(sc, "_blacklist_kinds", lambda session, device_id: frozenset(kinds))


def test_live_without_blacklists_is_plain_live_exists(monkeypatch):
    _kinds(monkeypatch)
    assert sc.blacklist_clauses(None, "d") == []
    (live,) = sc.blacklist_clauses(None, "d", live=True)
    assert "dead_at IS NULL" in _sql(select(Scene.id).where(live))


def test_live_with_hidden_sites_is_one_exists(monkeypatch):
    # Zamiast "ma zrodlo z ukrytych i nie ma spoza" (hash wszystkich zrodel ukrytych serwisow):
    # jeden EXISTS na zywe zrodlo spoza ukrytych.
    _kinds(monkeypatch, "site")
    (live,) = sc.blacklist_clauses(None, "d", live=True)
    sql = _sql(select(Scene.id).where(live))
    # Ukryte strony jako NOT EXISTS po hidden_sites, nie NOT IN z podzapytaniem (GOON-D9).
    assert sql.count("EXISTS") == 2 and "NOT (EXISTS" in sql and "hidden_sites" in sql
    assert "NOT IN" not in sql and "hidden_sites.origin = playback_sources.origin" in sql
    # Bez live zostaje stara postac (lista bez wymogu zywego zrodla), tez bez IN po podzapytaniu.
    (old,) = sc.blacklist_clauses(None, "d")
    old_sql = _sql(select(Scene.id).where(old))
    assert old_sql.count("EXISTS") == 4 and " IN (SELECT" not in old_sql


def test_site_screen_skips_hidden_sites_but_keeps_live(monkeypatch):
    _kinds(monkeypatch, "site")
    (live,) = sc.blacklist_clauses(None, "d", sites=False, live=True)
    assert "hidden_sites" not in _sql(select(Scene.id).where(live))


def test_blacklisted_studio_keeps_scenes_without_studio(monkeypatch):
    _kinds(monkeypatch, "studio")
    (clause,) = sc.blacklist_clauses(None, "d")
    sql = _sql(select(Scene.id).where(clause))
    assert "scenes.studio_id IS NULL OR" in sql



class _Ids:
    def __init__(self, ids):
        self.ids = ids

    def scalars(self, stmt):
        return iter(self.ids)


def test_blacklisted_tags_and_people_as_array_inside_favorites_join(monkeypatch):
    # GOON-AF: zlaczenie z blacklisted_tags czytalo wszystkie sceny ukrytych tagow; teraz lista
    # id jako tablica. Licznik "+N" sam laczy scene_performers, wiec podzapytania na aliasach.
    import uuid

    from app.models.favorite_performer import FavoritePerformer
    from app.models.scene import ScenePerformer

    _kinds(monkeypatch, "tag", "performer")
    clauses = sc.blacklist_clauses(_Ids([uuid.uuid4(), uuid.uuid4()]), "d")
    assert len(clauses) == 2
    stmt = (
        select(ScenePerformer.performer_id)
        .select_from(FavoritePerformer)
        .join(ScenePerformer, ScenePerformer.performer_id == FavoritePerformer.performer_id)
        .join(Scene, Scene.id == ScenePerformer.scene_id)
        .where(*clauses)
    )
    sql = _sql(stmt)
    assert "blacklisted_tags" not in sql and "blacklisted_performers" not in sql
    assert sql.count("= ANY (") == 2


def test_empty_id_list_after_stale_kinds_adds_nothing(monkeypatch):
    # Cache rodzajow zyje 5 minut; lista mogla zostac wyczyszczona na innym procesie.
    _kinds(monkeypatch, "tag")
    assert sc.blacklist_clauses(_Ids([]), "d") == []
