"""Zgloszenie 84f6dc6b (2026-11-09): 65s.io i 38x.io z xtapes, player "vp" z HLS w x-tracking."""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.extractors.hoster import direct_hls_hoster
from app.extractors.hosters import vplayer


def test_cipher_matches_browser_capture():
    # Wartosci przechwycone z crypto.subtle w Chrome na https://65s.io/lbkfj.
    assert vplayer._KEY.hex() == "1d54a1d53c1d56e1d6811d53c1d6831d"
    assert vplayer._iv("65s.io").hex() == "1f5101f5dd1f5111f6aa1f6e126a1363"
    assert vplayer.encrypt("lbkfj", "65s.io") == "1078fb29fd5aba41c29354829ef22dd9"
    assert vplayer.decrypt(vplayer.encrypt('{"a": 1}', "38x.io"), "38x.io") == '{"a": 1}'


def test_matches_only_vp_family():
    assert vplayer.matches("https://65s.io/lbkfj")
    assert vplayer.matches("https://38x.io/31wd")
    for other in ("https://74k.io/e/891468zqd78n", "https://44x.io/e/x.html", "https://playmate.to/embed/x"):
        assert not vplayer.matches(other)
    assert direct_hls_hoster("https://65s.io/lbkfj")
    assert direct_hls_hoster("https://playmate.to/embed/abc")
    assert direct_hls_hoster("https://88z.io/#ip3fsx")


def test_extract_reads_x_tracking(monkeypatch):
    payload = {"stream": {"hls": "https://s2.velvetbloomart.shop/cycdon2s/play/9uxtk/master.txt",
                          "tiktok": "https://65s.io/e/1/x/cycdon2s/play-tt/9uxtk/master.txt"}}
    seen = {}

    def fake_get(url, *, params, headers, impersonate, timeout):
        seen["url"], seen["params"] = url, params
        return SimpleNamespace(status_code=204, headers={"x-tracking": vplayer.encrypt(json.dumps(payload), "65s.io")})

    import curl_cffi.requests as cf
    monkeypatch.setattr(cf, "get", fake_get)
    out = vplayer.extract("https://65s.io/lbkfj")
    assert seen["url"] == "https://65s.io/api/stream/tracking"
    assert seen["params"] == {"c": "1078fb29fd5aba41c29354829ef22dd9", "ld": "1"}
    assert [(s.link, s.type, s.referer, s.raw) for s in out] == [
        ("https://s2.velvetbloomart.shop/cycdon2s/play/9uxtk/master.txt", "m3u8", "https://65s.io/",
         {"mobile_direct_ok": True})
    ]

    monkeypatch.setattr(cf, "get", lambda *a, **k: SimpleNamespace(status_code=204, headers={}))
    assert vplayer.extract("https://65s.io/zzzzz") == []


def test_txt_manifest_goes_through_hls_passthrough_with_referer():
    from app.api.playback import StreamLink, _proxify_link

    link = StreamLink(
        stream_url="https://s2.velvetbloomart.shop/cycdon2s/play/9uxtk/master.txt",
        embed_url=None, quality=None, type="m3u8", raw={"mobile_direct_ok": True},
    )
    out = _proxify_link(link, "https://65s.io/lbkfj")
    assert out.direct_url.startswith("/proxy/hls/") and out.direct_url.endswith("/play.m3u8")
    assert out.headers["Referer"] == "https://65s.io/lbkfj"


def test_88z_redirects_to_vp_player(monkeypatch):
    import curl_cffi.requests as cf

    payload = {"stream": {"hls": "https://s2.crystalpointenterprise.site/2ezoz6xs/play/9uxtk/master.txt"}}
    calls = []

    def fake_get(url, *, params, headers, impersonate, timeout):
        calls.append((url, params))
        if url.endswith("/api/public/resolve"):
            if params["file1"] == "gone12":
                return SimpleNamespace(status_code=200, headers={}, json=lambda: {"ok": False, "error": "not found"})
            return SimpleNamespace(status_code=200, headers={}, json=lambda: {"ok": True, "url": "https://38x.io/jb5k"})
        return SimpleNamespace(status_code=204, headers={"x-tracking": vplayer.encrypt(json.dumps(payload), "38x.io")})

    monkeypatch.setattr(cf, "get", fake_get)
    assert vplayer.matches("https://88z.io/#ucbce6")
    out = vplayer.extract("https://88z.io/#ucbce6")
    assert calls[0] == ("https://88z.io/api/public/resolve", {"file1": "ucbce6"})
    assert calls[1][0] == "https://38x.io/api/stream/tracking"
    assert out[0].link.endswith("/master.txt") and out[0].referer == "https://38x.io/"

    import pytest
    from app.extractors._models import HosterDead
    with pytest.raises(HosterDead):
        vplayer.extract("https://88z.io/#gone12")
