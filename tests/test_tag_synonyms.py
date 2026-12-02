"""Scalone tagi-synonimy (prosba Jana 18.11.2026)."""
from __future__ import annotations

from types import SimpleNamespace

from app.normalize.tag_synonyms import TAG_SYNONYMS, canonical_tag_slug


def test_map_has_no_chains_and_keeps_bigger():
    # Cel nigdy nie jest wariantem (jedno przejscie wystarcza) i nic nie wskazuje na siebie.
    assert not set(TAG_SYNONYMS) & set(TAG_SYNONYMS.values())
    assert all(d != k for d, k in TAG_SYNONYMS.items())
    assert canonical_tag_slug("big-boobs") == "big-tits"
    assert canonical_tag_slug("boobs") == "tits"
    assert canonical_tag_slug("big-cock") == "big-dick"  # zostaje tag z wieksza liczba scen
    assert canonical_tag_slug("dp") == "double-penetration"
    # oral to nie tylko blowjob (tez cunnilingus), wiec zostaje osobno.
    assert canonical_tag_slug("oral") == "oral"
    assert canonical_tag_slug("anal") == "anal"


def test_import_maps_variant_to_kept_tag(monkeypatch):
    from app.normalize.scenes import NormalizedTag
    from app.resolve import tag_resolver as tr

    asked = []
    kept = SimpleNamespace(slug="big-tits")

    class FakeSession:
        def execute(self, stmt):
            asked.append(stmt.compile().params)
            return SimpleNamespace(scalar_one_or_none=lambda: kept)

    monkeypatch.setattr(tr, "_canonical_dup2_slug", lambda session, slug: slug)
    got = tr.resolve_tag(FakeSession(), norm=NormalizedTag(name="Big Boobs", slug="big-boobs", external_id=None))
    assert got is kept
    assert "big-tits" in asked[0].values()
