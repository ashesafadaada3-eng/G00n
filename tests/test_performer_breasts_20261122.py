"""Biust modelek z TPDB i StashDB, filtr na liscie Performers (22.11.2026)."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.normalize.breasts import CUP_BUCKETS, cup_rank, parse_cup, stash_breast_type, tpdb_breast_type


@pytest.mark.parametrize(
    "raw,want",
    [
        ("34C", ("C", 34)),
        ("32DD", ("DD", 32)),
        ("42G", ("G", 42)),
        ("28AA", ("AA", 28)),
        ("34 D", ("D", 34)),
        ("36", (None, 36)),
        ("DD", ("DD", None)),
        ("c", ("C", None)),
        ("34B (natural)", ("B", 34)),
        ("34X", (None, 34)),
        ("Small", (None, None)),
        ("99C", ("C", None)),
        ("", (None, None)),
        (None, (None, None)),
    ],
)
def test_parse_cup(raw, want):
    assert parse_cup(raw) == want


def test_rank_order_and_buckets():
    assert cup_rank("B") < cup_rank("C") < cup_rank("DD") < cup_rank("G")
    assert cup_rank("DD") == cup_rank("E")
    assert cup_rank(None) is None
    lo, hi = CUP_BUCKETS["ddf"]
    assert lo <= cup_rank("F") <= hi and lo <= cup_rank("DDD") <= hi


def test_breast_type_sources():
    assert stash_breast_type("NATURAL") == "natural"
    assert stash_breast_type("FAKE") == "fake"
    assert stash_breast_type("NA") is None
    # TPDB false to wartosc domyslna, nie informacja
    assert tpdb_breast_type(False) is None
    assert tpdb_breast_type(True) == "fake"


def test_tpdb_scene_performer_carries_breasts():
    from app.connectors.tpdb import _parse_performer

    raw = {"name": "Lulu", "parent": {"id": "u1", "name": "Lulu Pretel", "extras": {
        "gender": "Female", "cupsize": "34C", "fake_boobs": True}}}
    p = _parse_performer(raw)
    assert (p.cup_size, p.band_size, p.breast_type) == ("C", 34, "fake")


def test_stashdb_scene_performer_carries_breasts():
    from app.connectors.stashdb import _parse_performer

    raw = {"performer": {"id": "s1", "name": "Angela White", "cup_size": "G",
                         "band_size": 42, "breast_type": "NATURAL"}}
    p = _parse_performer(raw)
    assert (p.cup_size, p.band_size, p.breast_type) == ("G", 42, "natural")


def test_resolver_only_fills_empty_fields():
    from app.connectors.base import RawPerformer
    from app.models.performer import Performer
    from app.normalize.scenes import normalize_performer
    from app.resolve.performer_resolver import _update_performer_fields

    perf = Performer(canonical_name="X", name_normalized="x", slug="x")
    _update_performer_fields(perf, normalize_performer(
        RawPerformer(name="X", cup_size="DD", band_size=32, breast_type="natural")))
    assert (perf.cup_size, perf.cup_rank, perf.band_size, perf.breast_type) == ("DD", 5, 32, "natural")
    _update_performer_fields(perf, normalize_performer(
        RawPerformer(name="X", cup_size="B", band_size=30, breast_type="fake")))
    assert (perf.cup_size, perf.band_size, perf.breast_type) == ("DD", 32, "natural")


def test_normalizer_drops_garbage():
    from app.connectors.base import RawPerformer
    from app.normalize.scenes import normalize_performer

    n = normalize_performer(RawPerformer(name="X", cup_size="Q", band_size=99, breast_type="big"))
    assert (n.cup_size, n.band_size, n.breast_type) == (None, None, None)


def test_api_filter_rejects_unknown_keys():
    from app.api.taxonomies import _breast_clauses

    assert _breast_clauses(None, None) == []
    assert len(_breast_clauses("ab,g", "natural")) == 2
    with pytest.raises(HTTPException):
        _breast_clauses("huge", None)
    with pytest.raises(HTTPException):
        _breast_clauses(None, "silicone")
