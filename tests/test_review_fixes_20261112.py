"""Poprawki po przegladzie kodu 2026-11-12."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.connectors.direct_scrapers._browse_base import ListingUnavailable
from app.connectors.direct_scrapers.xmoviesforyou import XMoviesForYouScraper

_CARD = (
    '<a href="/{slug}" class="group block"><img src="https://xmoviescdn.online/a.webp" '
    'alt="[RealityJunkies] Nicole Aria (Booty Thick / 10.23.2026)"></a>'
)


def _scraper(monkeypatch, status: int, text: str) -> XMoviesForYouScraper:
    s = XMoviesForYouScraper()
    monkeypatch.setattr(s, "_get_page", lambda url: SimpleNamespace(status_code=status, text=text))
    monkeypatch.setattr(
        "app.connectors.direct_scrapers.xmoviesforyou.phash_fingerprints", lambda *a, **k: []
    )
    return s


def test_xmoviesforyou_blocked_listing_is_not_catalog_end(monkeypatch):
    # Wczesniej strona Cloudflare szla do parsera, dawala [] i deep-crawl konczyl katalog.
    s = _scraper(monkeypatch, 403, "<title>Just a moment...</title>")
    with pytest.raises(ListingUnavailable) as e:
        s.crawl_page(7)
    assert not e.value.rejected_only
    s = _scraper(monkeypatch, 200, "<html><title>Just a moment...</title>cf_chl_opt</html>")
    with pytest.raises(ListingUnavailable):
        s.crawl_page(7)


def test_xmoviesforyou_listing_end_and_normal_page(monkeypatch):
    assert _scraper(monkeypatch, 404, "not found").crawl_page(400) == []
    page = _CARD.format(slug="nicole-aria-booty-thick") + _CARD.format(slug="nicole-aria-booty-thick")
    scenes = _scraper(monkeypatch, 200, page).crawl_page(2)
    assert [sc.title for sc in scenes] == ["Booty Thick"]
    assert scenes[0].studio.name == "RealityJunkies"
    with pytest.raises(ListingUnavailable):
        _scraper(monkeypatch, 200, "<html>nic</html>").crawl_page(1)


def test_fpoxxx_ranks_with_native_sources():
    # fpoxxx gra w 97% przez resolver na telefonie; is_vps_blocked_fallback ma go nie lapac.
    from app.extractors import is_vps_blocked_fallback

    assert not is_vps_blocked_fallback("fpoxxx")
    assert is_vps_blocked_fallback("pornxpph")


def _phash_norm(duration_sec, ps_duration):
    from app.connectors.base import RawPlaybackSource
    from app.normalize.scenes import NormalizedScene

    return NormalizedScene(
        external_id="x:1", title="Scene", title_normalized="scene", slug="scene",
        release_date=None, description=None, duration_sec=duration_sec, code=None,
        director=None, url=None, fingerprints=[("phash", "ab" * 8)],
        playback_sources=[RawPlaybackSource(
            origin="tube:x", page_url="https://x.test/1", duration_sec=ps_duration,
        )],
    )


@pytest.mark.parametrize(
    "norm_dur,ps_dur,path",
    [(None, 600, "fp_phash_review"), (None, 1790, "fp_phash"), (None, None, "fp_phash")],
)
def test_phash_guard_uses_source_duration(monkeypatch, norm_dur, ps_dur, path):
    # Dlugosc tylko na zrodle (typowe dla tubow) omijala straz dlugosci przy phash.
    import uuid

    from app.resolve import scene_resolver as sr

    match = SimpleNamespace(id=uuid.uuid4(), duration_sec=1800, title_normalized="scene")
    created = SimpleNamespace(id=uuid.uuid4())
    session = SimpleNamespace(get=lambda *a: None, add=lambda *a: None)
    monkeypatch.setattr(sr, "find_by_external_ref", lambda *a, **k: None)
    monkeypatch.setattr(sr, "find_by_cross_source_refs", lambda *a, **k: None)
    monkeypatch.setattr(sr, "find_by_phash_within", lambda *a, **k: (match, 2))
    monkeypatch.setattr(sr, "_has_ref_from_source", lambda *a: False)
    monkeypatch.setattr(sr, "_create_canonical", lambda *a, **k: created)
    for name in ("_attach_external_ref", "_sync_attached_entities", "_update_scene_fields"):
        monkeypatch.setattr(sr, name, lambda *a, **k: None)
    res = sr.resolve_scene(session, norm=_phash_norm(norm_dur, ps_dur), source_id=uuid.uuid4())
    assert res.path == path


class _FakeCffiResponse:
    def __init__(self, status, location=None):
        self.status_code = status
        self.headers = {"location": location} if location else {}
        self.closed = False

    async def aclose(self):
        self.closed = True


class _FakeCffiSession:
    def __init__(self, chain):
        self.chain = chain
        self.urls = []

    async def get(self, url, **kw):
        assert kw["allow_redirects"] is False
        self.urls.append(url)
        return self.chain[url]


def _public_only(monkeypatch):
    from app.api import stream_proxy

    async def fake(host):
        return host is not None and not host.startswith("10.")

    monkeypatch.setattr(stream_proxy, "_host_is_public", fake)
    return stream_proxy


def test_cffi_get_blocks_redirect_to_private_host(monkeypatch):
    import asyncio

    sp = _public_only(monkeypatch)
    hop = _FakeCffiResponse(302, "http://10.0.0.5/admin")
    s = _FakeCffiSession({"https://cdn.test/v.mp4": hop})
    assert asyncio.run(sp._cffi_get(s, "https://cdn.test/v.mp4", stream=True)) is None
    assert s.urls == ["https://cdn.test/v.mp4"] and hop.closed


def test_cffi_get_follows_public_redirects(monkeypatch):
    import asyncio

    sp = _public_only(monkeypatch)
    final = _FakeCffiResponse(200)
    s = _FakeCffiSession({
        "https://a.test/v": _FakeCffiResponse(301, "/w"),
        "https://a.test/w": _FakeCffiResponse(302, "https://b.test/x.mp4"),
        "https://b.test/x.mp4": final,
    })
    assert asyncio.run(sp._cffi_get(s, "https://a.test/v")) is final
    loop = _FakeCffiSession({"https://a.test/v": _FakeCffiResponse(302, "https://a.test/v")})
    assert asyncio.run(sp._cffi_get(loop, "https://a.test/v", max_hops=3)) is None
    assert len(loop.urls) == 4


def test_sxyland_bad_upload_date_is_none():
    from datetime import date

    from app.connectors.direct_scrapers.sxyland import _parse_date

    assert _parse_date("2026-11-03T10:00:00Z") == date(2026, 11, 3)
    assert _parse_date("2026-11-03 garbage") == date(2026, 11, 3)
    assert _parse_date("2026-13-45 garbage") is None
    assert _parse_date("yesterday") is None


def test_fullporner_bad_info_keeps_scene(monkeypatch):
    from app.connectors.direct_scrapers import fullporner as fp

    monkeypatch.setattr(fp, "phash_fingerprints", lambda *a, **k: [])
    html = (
        "<h2>Night Shift</h2><p><b>Pornstars:</b> <a href=\"/pornstar/anna-x\">anna x</a></p>"
        '<span class="create">99999999999999999</span></div><div>36:</div>'
    )
    scene = fp.FullPornerScraper()._parse_detail("https://fullporner.com/watch/abc", html)
    assert scene is not None and scene.title == "Night Shift"
    assert scene.release_date is None and scene.duration_sec is None
