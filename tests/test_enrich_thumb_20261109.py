"""Przeglad 2026-11-09: enrich-thumbnail pisze tylko do pobranego zrodla i patrzy na tier."""
from __future__ import annotations

import uuid
from types import SimpleNamespace

from app.api import scenes as api
from app.extractors import _fetch
from app.extractors._fetch import FetchResult


class _S:
    def __init__(self, sources):
        self.sources = sources
        self.commits = 0

    def get(self, _model, _id):
        return SimpleNamespace(id=_id)

    def execute(self, _stmt):
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.sources))

    def commit(self):
        self.commits += 1


def _src(origin, page, thumb):
    return SimpleNamespace(origin=origin, page_url=page, thumbnail_url=thumb)


def test_writes_only_fetched_source_and_skips_hqporner(monkeypatch):
    hq = _src("tube:hqpornercom", "https://hqporner.com/hdporn/1-x.html", None)
    pt = _src("tube:porntrexcom", "https://www.porntrex.com/video/1/x", None)
    other = _src("tube:fullporner", "https://fullporner.com/watch/abc", None)
    fetched = []

    def fake_page_get(url, **_k):
        fetched.append(url)
        return FetchResult(200, '<meta property="og:image" content="//ptx.cdntrex.com/a.jpg">', url)

    monkeypatch.setattr(_fetch, "page_get", fake_page_get)
    out = api.enrich_thumbnail_from_tube(scene_id=uuid.uuid4(), session=_S([hq, pt, other]), force=False)
    assert fetched == ["https://www.porntrex.com/video/1/x"]
    assert out.thumbnail_url == "https://ptx.cdntrex.com/a.jpg" and out.sources_updated == 1
    assert pt.thumbnail_url == "https://ptx.cdntrex.com/a.jpg"
    assert other.thumbnail_url is None and hq.thumbnail_url is None


def test_stable_thumb_short_circuits_but_dead_only_does_not(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "page_get", lambda url, **_k: (calls.append(url), FetchResult(404, "", url))[1])
    ok = _src("tube:xvideoscom", "https://www.xvideos.com/video1/x", "https://img.xvideos-cdn.com/a.jpg")
    api.enrich_thumbnail_from_tube(scene_id=uuid.uuid4(), session=_S([ok]), force=False)
    assert calls == []

    flaky = _src("tube:fullmoviesxxx", "https://fullmovies.xxx/videos/1/x/", "https://img.fullmovies.xxx/1.jpg")
    api.enrich_thumbnail_from_tube(scene_id=uuid.uuid4(), session=_S([flaky]), force=False)
    assert calls == ["https://fullmovies.xxx/videos/1/x/"]
    assert flaky.thumbnail_url == "https://img.fullmovies.xxx/1.jpg"  # 404 nie rusza adresu


def test_same_flaky_url_tries_next_source(monkeypatch):
    a = _src("tube:fullmoviesxxx", "https://fullmovies.xxx/videos/1/x/", "https://img.fullmovies.xxx/1.jpg")
    b = _src("tube:hdporngg", "https://hdporn.gg/videos/1/x/", "https://img.hdporn.gg/1.jpg")
    pages = {
        a.page_url: '<meta property="og:image" content="https://img.fullmovies.xxx/1.jpg">',
        b.page_url: '<meta property="og:image" content="https://cdn.hdporn.gg/new.jpg">',
    }
    monkeypatch.setattr(_fetch, "page_get", lambda url, **_k: FetchResult(200, pages[url], url))
    out = api.enrich_thumbnail_from_tube(scene_id=uuid.uuid4(), session=_S([a, b]), force=True)
    assert out.thumbnail_url == "https://cdn.hdporn.gg/new.jpg" and out.tube_used == "hdporngg"
    assert a.thumbnail_url == "https://img.fullmovies.xxx/1.jpg"
