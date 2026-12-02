"""pornbusy: Fluid Player z plikiem w <video><source> i nieznane hostery do telefonu (1.12.2026)."""
from __future__ import annotations

import pytest

_FLUID_PAGE = (
    '<meta itemprop="embedUrl" content="https://cdn.fluidplayer.com/v3/current/fluidplayer.min.js" />'
    '<div class="video-player"><div class="responsive-player">'
    '<script src="https://cdn.fluidplayer.com/v3/current/fluidplayer.min.js"></script>'
    '<div style="width: 100%;">   <video id="my-video">     '
    '<source src="https://vf.zpi.cx/s13/x2JskT9JLa.mp4" type="video/mp4" />   </video> </div>'
)


def test_fluid_player_page_gives_zpi_file(monkeypatch):
    from app.extractors.tubes import pornbusy

    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: _FLUID_PAGE)
    monkeypatch.setattr(pornbusy, "extract_stream_from_hoster",
                        lambda *_a, **_k: pytest.fail("skrypt odtwarzacza to nie hoster"))
    out = pornbusy.extract("https://pornbusy.com/vanille-espanolas/")
    assert out[0].type == "mp4" and out[0].link == "https://vf.zpi.cx/s13/x2JskT9JLa.mp4"
    assert out[0].raw.get("mobile_direct_ok")


def test_unknown_hoster_goes_to_phone(monkeypatch):
    from app.extractors.tubes import pornbusy

    page = '<meta itemprop="embedURL" content="https://gosbagotui.com/e/m8nvq7txc5qf">'
    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: page)
    monkeypatch.setattr(pornbusy, "extract_stream_from_hoster", lambda *_a, **_k: None)
    out = pornbusy.extract("https://pornbusy.com/boss-overload/")
    assert out[0].type == "hoster" and out[0].link == "https://gosbagotui.com/e/m8nvq7txc5qf"
    assert out[0].referer == "https://pornbusy.com/boss-overload/"


def test_page_without_player_still_none(monkeypatch):
    from app.extractors.tubes import pornbusy

    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: "<html><p>nic</p></html>")
    assert pornbusy.extract("https://pornbusy.com/x/") is None
