"""Zgloszenia 2026-11-10."""
from __future__ import annotations

from app.connectors.paradisehill import _parse_detail

_PAGE = """<html><div class="block-inside" itemscope itemtype="http://schema.org/Movie">
<h1 class="title-inside" itemprop="name">{title}</h1></div>
<script>var videoList = {videos};</script></html>"""


def test_paradisehill_page_without_video_is_skipped():
    # e0c97ed9: testowa strona "titleOK" z pusta lista wideo weszla jako film.
    assert _parse_detail("fb1cd55eadc2a", _PAGE.format(title="titleOK", videos="[]")) is None
    ok = _parse_detail(
        "abc", _PAGE.format(title="Real Movie", videos='[{"sources":[{"src":"https://v1/x.mp4"}]}]')
    )
    assert ok is not None and ok.title == "Real Movie"


def test_rule34video_has_own_duration_floor(monkeypatch):
    # 1d552f2a: rule34video (mediana 68 s) tracil przy wspolnym progu 180 s ok. 70% katalogu.
    from types import SimpleNamespace

    from app.connectors.direct_scrapers import rule34video
    from app.resolve import gates

    monkeypatch.setattr(gates, "get_settings", lambda: SimpleNamespace(min_ingest_duration_sec=180))
    assert gates.short_reason(90, "tube:rule34video") is None
    assert gates.short_reason(45, "tube:rule34video") == gates.REASON_TOO_SHORT
    assert gates.short_reason(90, "tube:xvideoscom") == gates.REASON_TOO_SHORT
    assert rule34video._min_duration() == 60
    monkeypatch.setattr(gates, "get_settings", lambda: SimpleNamespace(min_ingest_duration_sec=0))
    assert gates.short_reason(10, "tube:rule34video") is None


def test_cdn_warm_queues_once_per_page_and_only_known_origins(monkeypatch):
    # 8d554535: zimny CDN porntrex, start pliku budzimy przy otwarciu sceny.
    from types import SimpleNamespace

    from app.extractors import cdn_warm

    submitted = []
    monkeypatch.setattr(cdn_warm, "_recent", {})
    monkeypatch.setattr(cdn_warm, "_pending", 0)
    monkeypatch.setattr(cdn_warm._pool, "submit", lambda fn, *a: submitted.append(a))
    srcs = [
        SimpleNamespace(origin="tube:porntrexcom", page_url="https://porntrex.com/video/1/x"),
        SimpleNamespace(origin="tube:xvideoscom", page_url="https://www.xvideos.com/video1/x"),
        SimpleNamespace(origin="tube:watchporn", page_url="https://watchporn.to/video/2/y/"),
    ]
    assert cdn_warm.warm_sources(srcs) == 2
    assert cdn_warm.warm_sources(srcs) == 0  # ta sama strona raz na 10 min
    assert [a[0] for a in submitted] == ["porntrexcom", "watchporn"]


def test_cdn_warm_touches_start_of_each_resolved_quality(monkeypatch):
    from types import SimpleNamespace

    from app import extractors
    from app.extractors import cdn_warm

    touched = []
    monkeypatch.setattr(cdn_warm, "_pending", 1)
    monkeypatch.setattr(extractors, "try_extract", lambda tag, url: [
        SimpleNamespace(link="https://pcdn.cdntrex.com/a_720p.mp4?md5=x", referer="https://www.porntrex.com/"),
        SimpleNamespace(link="https://www.porntrex.com/get_file/1/abc/", referer=None),
    ])
    monkeypatch.setattr(cdn_warm, "_touch", lambda url, ref, off: touched.append((url[:30], off)))
    cdn_warm._warm_page("porntrexcom", "https://porntrex.com/video/1/x")
    assert touched == [("https://pcdn.cdntrex.com/a_720", 0), ("https://pcdn.cdntrex.com/a_720", 4_000_000)]
    assert cdn_warm._pending == 0
