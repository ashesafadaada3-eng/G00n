"""xtapes: dlugosc z 74k.io, gdy wpis nie ma vplayera (22.11.2026, 107 scen poza feedem)."""
from __future__ import annotations

from types import SimpleNamespace

from app.extractors import _fetch
from app.extractors import duration_extract as de


def test_xtapes_74k_only_page_gets_length(monkeypatch):
    page = (
        '<iframe src="https://74k.io/e/piqq7m12znnh" allowfullscreen></iframe>'
        '<iframe src="https://www5.cbox.ws/box/?boxid=1"></iframe>'
    )
    player = 'jwplayer("v").setup({sources:[{file:"https://x/master.m3u8"}], duration: "1922"});'
    asked: list[str] = []

    def fake_get(url, **_kw):
        asked.append(url)
        return SimpleNamespace(status_code=200, text=player, url=url)

    monkeypatch.setattr(_fetch, "browser_get", fake_get)
    assert de.xtapes_length(page, "https://xtapes.la/video/x/") == 1922
    assert asked == ["https://74k.io/e/piqq7m12znnh"]
    assert de.ORIGIN_DURATION_RESOLVERS["tube:xtapes"] is de.xtapes_length


def test_lulu_regex_still_matches_lulu_and_now_74k():
    assert de._LULU_EMBED_RE.search('src="https://lplaygo.com/e/tc415amai3ar"')
    assert de._LULU_EMBED_RE.search('src="https://74k.io/e/piqq7m12znnh"')
    assert not de._LULU_EMBED_RE.search('src="https://74k.io/d/piqq7m12znnh"')
