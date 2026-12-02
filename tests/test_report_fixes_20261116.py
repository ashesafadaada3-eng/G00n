"""Zgloszenia 2026-11-15/16."""
from __future__ import annotations

from app.api import scenes


def test_vertical_pool_serves_stale_and_refreshes_in_background(monkeypatch):
    # 800fd796/78e05d28: co 5 min ktos czekal 5-8 s na liczenie puli JAV.
    loads, refreshes = [], []
    monkeypatch.setattr(scenes, "_VERTICAL_POOL_CACHE", {})
    monkeypatch.setattr(scenes, "_load_vertical_pool", lambda s, v, n: loads.append((v, n)) or ["a", "b"])
    monkeypatch.setattr(scenes, "_refresh_vertical_pool_async", lambda key: refreshes.append(key))
    assert scenes._vertical_recent_ids(None, "jav", 1600) == ["a", "b"]
    assert loads == [("jav", 1600)] and not refreshes
    # Swieza pula: bez zapytania i bez odswiezania.
    assert scenes._vertical_recent_ids(None, "jav", 1600) == ["a", "b"] and len(loads) == 1
    # Przeterminowana: stara pula od razu, odswiezenie zlecone w tle, bez zapytania w zadaniu.
    ts, ids = scenes._VERTICAL_POOL_CACHE[("jav", 1600)]
    scenes._VERTICAL_POOL_CACHE[("jav", 1600)] = (ts - scenes._VERTICAL_POOL_TTL - 1, ids)
    assert scenes._vertical_recent_ids(None, "jav", 1600) == ["a", "b"]
    assert len(loads) == 1 and refreshes == [("jav", 1600)]


def test_vertical_pool_limit_matches_feed_window():
    assert scenes.vertical_pool_limit(50) == scenes._FEED_DIVERSE_PAGES * 50 * 4
