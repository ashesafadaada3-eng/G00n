"""Zgloszenia i Sentry z 4.11.2026: filmik reklamowy bigwarp, linki dood.to, ciche blokady listingu."""
import logging
from types import SimpleNamespace

import pytest

from app.extractors import hoster
from app.extractors._models import HosterDead
from app.extractors.tubes import _embed_iframe
from app.scheduler.ingest_watchdog import _FROZEN_BROWSE

_BIGWARP = """<script>jwplayer("vplayer").setup({
  sources: [{file:"https://bigwarp.pro/player/321b.mp4",label:"HD"}],
  image: "https://fs73.bigwarp.io/i/02/00919/qtc80gxxww7a.jpg"});</script>"""


def _fake_get(html: str):
    return lambda url, **kw: SimpleNamespace(status_code=200, text=html, url=url, raise_for_status=lambda: None)


def test_bigwarp_placeholder_is_dead(monkeypatch) -> None:
    monkeypatch.setattr(hoster, "browser_get", _fake_get(_BIGWARP))
    with pytest.raises(HosterDead, match="plik usuniety"):
        hoster.extract_stream_from_hoster("https://bigwarp.io/embed-x.html", referer="https://t/", timeout=5)


def test_bigwarp_dropped_from_players_when_only_one(monkeypatch) -> None:
    page = '<button data-embed="https://bigwarp.io/embed-x.html">x</button>'
    monkeypatch.setattr(hoster, "browser_get", _fake_get(_BIGWARP))
    with pytest.raises(HosterDead):
        _embed_iframe.extract("https://t/post/", timeout=20.0, page_html=page)


def test_anchor_matches_dood_to_and_blacklist_keeps_streamtape() -> None:
    html = (
        '<a href="https://streamtape.com/v/abc" target="_blank">S</a>'
        '<a href="https://dood.to/d/lqk86k4fa4ky" target="_blank">D</a>'
    )
    urls = [m.group("url") for m in _embed_iframe._ANCHOR_HOSTER_RE.finditer(html)]
    assert "https://dood.to/d/lqk86k4fa4ky" in urls


def test_dood_only_post_gives_hoster_for_phone(monkeypatch) -> None:
    page = (
        '<a href="https://streamtape.com/v/abc" target="_blank">S</a>'
        '<a href="https://dood.to/d/lqk86k4fa4ky" target="_blank">D</a>'
    )
    monkeypatch.setattr(hoster, "browser_get", _fake_get("<html>Just a moment...</html>"))
    res = _embed_iframe.extract("https://xmoviesforyou.com/x", timeout=20.0, page_html=page)
    assert res and res[0].link == "https://dood.to/d/lqk86k4fa4ky" and res[0].type == "hoster"


def test_xmoviesforyou_alt_without_title() -> None:
    from datetime import date

    from app.connectors.direct_scrapers.xmoviesforyou import parse_alt

    assert parse_alt("[RealityJunkies] Nicole Aria (Booty Thick / 10.23.2026)") == (
        "RealityJunkies", "Booty Thick", ["Nicole Aria"], date(2026, 10, 23),
    )
    assert parse_alt("[AnalVault] Cintia Lara (01.20.2026)") == (
        "AnalVault", "Cintia Lara", ["Cintia Lara"], date(2026, 1, 20),
    )
    assert parse_alt("[ATKGirlfriends] Creampie Me And Watch Me Pee 15 (08.29.2025)") == (
        "ATKGirlfriends", "Creampie Me And Watch Me Pee 15", [], date(2025, 8, 29),
    )
    assert parse_alt("[BrazzersExxtra] Best Of ZZ: Megan Rain (12.30.2025)")[2] == []
    assert parse_alt("bez formatu") is None


def test_yesporn_frozen_for_freshness_watchdog() -> None:
    assert "yespornvip" in _FROZEN_BROWSE


def test_listing_block_is_warning_not_sentry_event(monkeypatch, caplog) -> None:
    from app import ingest
    from app.connectors.direct_scrapers._browse_base import ListingUnavailable

    class _Run:
        id = 1

    class _Session:
        def add(self, o): o.id = 1
        def flush(self): pass
        def get(self, *a): return SimpleNamespace()

    class _Scope:
        def __enter__(self): return _Session()
        def __exit__(self, *a): return False

    monkeypatch.setattr(ingest, "session_scope", lambda: _Scope())
    monkeypatch.setattr(ingest, "get_or_create_source", lambda *a, **k: SimpleNamespace(id=1))

    def blocked(_since):
        raise ListingUnavailable("supjav strona 1: listing niedostepny")

    with caplog.at_level(logging.WARNING, logger="app.ingest"):
        ingest.run_ingest(
            source_kind="x", source_name="x", label="browse-latest:x",
            fetch=blocked, process=lambda *a: None,
        )
    levels = {r.levelno for r in caplog.records if "listing" in r.getMessage()}
    assert levels == {logging.WARNING}


@pytest.mark.parametrize(
    "url", ["https://mixdrop.my/e/a", "https://miixdrop.co/e/a", "https://miiixdrop.net/f/a",
            "https://m1xdrop.bz/e/a", "https://mxdrop.click/e/a"],
)
def test_mixdrop_domains(url) -> None:
    assert hoster.MIXDROP_EMBED_RE.search(url)
    assert _embed_iframe._ANCHOR_HOSTER_RE.search(f'<a href="{url}">x</a>')


def test_mixdrop_regex_keeps_other_hosts_out() -> None:
    assert not hoster.MIXDROP_EMBED_RE.search("https://example.com/mixdrop/e/a")
    assert not hoster.MIXDROP_EMBED_RE.search("https://notmixdrop.com/e/a")


def test_mixdrop_stream_carries_embed_and_new_app_gets_it(monkeypatch) -> None:
    from app.api.playback import StreamLink, _phone_embed_links, _phone_resolves_mixdrop

    cdn = "https://x.mxcontent.net/v2/a.mp4?s=1&e=2&_t=3"
    monkeypatch.setattr(_embed_iframe, "extract_stream_from_hoster", lambda *a, **k: cdn)
    page = '<a href="https://miiixdrop.net/f/abc" target="_blank">M</a>'
    res = _embed_iframe.extract("https://xmoviesforyou.com/x", timeout=20.0, page_html=page)
    assert res[0].link == cdn and res[0].raw == {"phone_embed": "https://miiixdrop.net/e/abc"}

    mp4 = StreamLink(stream_url="/proxy/t/play.mp4", type="mp4", raw=res[0].raw)
    same_embed = StreamLink(embed_url="https://miiixdrop.net/e/abc", type="hoster")
    other = StreamLink(embed_url="https://playmogo.com/d/x", type="hoster")
    out = _phone_embed_links([mp4, same_embed, other])
    assert [(x.embed_url, x.type) for x in out] == [
        ("https://miiixdrop.net/e/abc", "hoster"), ("https://playmogo.com/d/x", "hoster"),
    ]
    assert out[0].stream_url is None and out[0].raw == {"proxy_url": "/proxy/t/play.mp4"}

    assert _phone_resolves_mixdrop("mixdrop") and _phone_resolves_mixdrop("voe,mixdrop")
    assert not _phone_resolves_mixdrop(None) and not _phone_resolves_mixdrop("")


def test_resolve_endpoints_read_hosters_header() -> None:
    import inspect

    from app.api import playback

    sig = inspect.signature(playback.resolve_movie_playback)
    assert "x_goon_hosters" in sig.parameters
    assert "x_goon_hosters" in inspect.signature(playback.resolve_playback).parameters
