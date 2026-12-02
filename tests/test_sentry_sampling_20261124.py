"""Pomiar czasu w Sentry tylko dla zapytan, na ktore czeka uzytkownik (24.11.2026)."""
from __future__ import annotations

import pytest

from app.sentry_sampling import traces_sampler


def _ctx(path, parent=None):
    return {"asgi_scope": {"path": path}, "parent_sampled": parent}


@pytest.mark.parametrize("path", [
    "/proxy/img/abc/x.jpg", "/proxy/abc/play.mp4", "/proxy/sxyprn-thumb/1",
    "/expo-updates/manifest", "/playback-events", "/clips/events",
    "/scene/0a1b", "/p/angela-white", "/studio/brazzers", "/sitemap/scenes-3.xml", "/sitemap.xml",
    "/", "/robots.txt", "/2257", "/get", "/abc123.html",
    "/scenes/0a1b/progress", "/movies/0a1b/progress",
])
def test_noise_is_not_traced(path):
    assert traces_sampler(_ctx(path), 0.1) == 0.0
    assert traces_sampler(_ctx(path, parent=True), 0.1) == 0.0


@pytest.mark.parametrize("path", [
    "/scenes", "/scenes/0a1b", "/scenes/0a1b/similar", "/scenes/0a1b/playback/1/resolve",
    "/movies", "/performers", "/studios", "/clips/feed", "/watch/recent",
])
def test_user_facing_api_uses_default_rate(path):
    assert traces_sampler(_ctx(path), 0.1) == 0.1


def test_follows_app_decision():
    assert traces_sampler(_ctx("/scenes", parent=True), 0.1) == 1.0
    assert traces_sampler(_ctx("/scenes", parent=False), 0.1) == 0.0
