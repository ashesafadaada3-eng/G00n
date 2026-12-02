"""Martwe domeny lulustream na lplaygo.com (22.11.2026, latestpornvideo 52% udanych)."""
from __future__ import annotations

import pytest

from app.extractors.lulu import live_lulu_url


@pytest.mark.parametrize(
    "src,want",
    [
        ("https://luluvdo.com/e/h3ufpgiptady", "https://lplaygo.com/e/h3ufpgiptady"),
        ("https://www.luluvid.com/e/k1ofuhupbdw5", "https://lplaygo.com/e/k1ofuhupbdw5"),
        ("//lulust.com/e/abc123def456", "https://lplaygo.com/e/abc123def456"),
        ("https://luluvido.com/e/qjl3j9uhdslu", "https://lplaygo.com/e/qjl3j9uhdslu"),
        # zywe domeny i inne hostery bez zmian
        ("https://lplaygo.com/e/yj7kh60bamko", "https://lplaygo.com/e/yj7kh60bamko"),
        ("https://lulustream.com/e/yj7kh60bamko", "https://lulustream.com/e/yj7kh60bamko"),
        ("https://playmogo.com/e/abc", "https://playmogo.com/e/abc"),
        ("https://example.com/?u=https://luluvdo.com/e/x", "https://example.com/?u=https://luluvdo.com/e/x"),
        ("", ""),
    ],
)
def test_live_lulu_url(src, want):
    assert live_lulu_url(src) == want


def test_embed_iframe_rewrites_dead_lulu(monkeypatch):
    from app.extractors.tubes import _embed_iframe as ei

    page = '<html><iframe src="https://luluvdo.com/e/h3ufpgiptady" allowfullscreen></iframe></html>'
    seen: list[str] = []

    def fake_hoster(url, *a, **k):
        seen.append(url)
        return None

    monkeypatch.setattr(ei, "extract_stream_from_hoster", fake_hoster, raising=False)
    out = ei.extract("https://latestpornvideo.com/1156861/", page_html=page) or []
    links = [s.link for s in out] + seen
    assert any("lplaygo.com/e/h3ufpgiptady" in u for u in links)
    assert not any("luluvdo.com" in u for u in links)


def test_movie_lplaygo_goes_to_phone():
    from app.api.playback import _PHONE_RESOLVE_HOSTER_RE

    assert _PHONE_RESOLVE_HOSTER_RE.search("https://lplaygo.com/e/qjl3j9uhdslu")
    assert _PHONE_RESOLVE_HOSTER_RE.search("https://sextapes.to/e/abc")
    assert not _PHONE_RESOLVE_HOSTER_RE.search("https://mixdrop.ag/e/abc")
