"""Ocena 0 z TPDB to brak oceny, nie "0.0" na plakacie (zgloszenie 37eef4f1, 27.11.2026)."""
from __future__ import annotations

from app.connectors.tpdb import _parse_movie


def test_tpdb_zero_rating_is_none():
    base = {"id": "u1", "title": "Lush Threes", "date": "2023-01-01"}
    assert _parse_movie({**base, "rating": 0}).rating is None
    assert _parse_movie({**base, "rating": "0"}).rating is None
    assert _parse_movie({**base, "rating": 7.5}).rating == 7.5
    assert _parse_movie({**base}).rating is None
