"""Przeglad 2026-11-09, etap 1: bramki skrotow wspolne dla importu i dlugosci dopisanej pozniej."""
from __future__ import annotations

from app.resolve import gates
from app.scheduler import duration_backfill as db


def test_short_reason():
    assert gates.short_reason(120, "tube:xhamstercom") == gates.REASON_TOO_SHORT
    assert gates.short_reason(480, "tube:xvideoscom") == gates.REASON_TRAILER_8MIN
    # 8 min na tubie spoza listy to zwykla scena.
    assert gates.short_reason(480, "tube:xhamstercom") is None
    assert gates.short_reason(1500, "tube:xvideoscom") is None
    assert gates.short_reason(None, "tube:xvideoscom") is None


class _S:
    def __init__(self):
        self.sql = []

    def execute(self, stmt, params):
        self.sql.append((" ".join(str(stmt).split()), params))


def test_store_found_duration_retires_short_source_without_touching_scene():
    s = _S()
    assert db.store_found_duration(s, scene_id="sc", page_url="u", origin="tube:xnxxcom", duration_sec=480) == "skrot 8 min"
    assert len(s.sql) == 1 and s.sql[0][0].startswith("UPDATE playback_sources SET duration_sec")
    assert "dead_at = now()" in s.sql[0][0] and s.sql[0][1]["r"] == "skrot 8 min"

    s = _S()
    assert db.store_found_duration(s, scene_id="sc", page_url="u", origin="tube:xnxxcom", duration_sec=1900) is None
    assert s.sql[0][0].startswith("UPDATE scenes SET duration_sec") and "dead_at" not in s.sql[1][0]


def test_ingest_gates_use_shared_rules():
    from types import SimpleNamespace

    from app import ingest

    assert ingest._TRAILER_8MIN_ORIGINS is gates.TRAILER_8MIN_ORIGINS
    norm = SimpleNamespace(duration_sec=None, playback_sources=[SimpleNamespace(origin="tube:xvideoscom", duration_sec=480)])
    assert ingest._skip_tube_trailer_8min(norm)
    norm.playback_sources[0].origin = "tube:xhamstercom"
    assert not ingest._skip_tube_trailer_8min(norm)


def test_webview_shift_alerts_only_on_drop():
    from types import SimpleNamespace

    from app.scheduler import quality_watchdog as qw

    rows = [
        SimpleNamespace(origin="mangoporn:mixdrop", att24=40, wv24=36, attb=200, wvb=4),   # padl
        SimpleNamespace(origin="pandamovies:vidara", att24=40, wv24=40, attb=80, wvb=78),  # zawsze WebView
        SimpleNamespace(origin="tube:x", att24=40, wv24=2, attb=200, wvb=3),               # zdrowy
        SimpleNamespace(origin="tube:y", att24=10, wv24=10, attb=200, wvb=0),              # za malo prob
    ]

    class _S:
        def execute(self, *_a, **_k):
            return SimpleNamespace(all=lambda: rows)

    out = qw.check_webview_shift(_S())
    assert [x["origin"] for x in out] == ["mangoporn:mixdrop"]
    assert out[0]["bucket"] == "webview_shift"
