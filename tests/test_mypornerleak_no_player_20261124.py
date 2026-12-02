"""mypornerleak: wpis bez przyciskow kau w HTML i tak ma ramki z API (24.11.2026)."""
from __future__ import annotations

import json
import sys
import time
import types

from app.extractors.tubes import _embed_iframe as ei

_CFG = 'const kauCfg={"api":"https:\\/\\/tv.mypornerleak.com\\/wp-json\\/kau\\/v1\\/stream","nonce":"3f"};'
_REST = '<link rel="alternate" type="application/json" href="https://tv.mypornerleak.com/wp-json/wp/v2/posts/19260" />'


def _fake_curl(monkeypatch, answers):
    asked = []

    def post(url, data=None, **_kw):
        body = json.loads(data)
        asked.append((body["id"], body["p"]))
        u = answers.get(body["p"])
        if u:
            return types.SimpleNamespace(status_code=200, json=lambda: {"u": u})
        return types.SimpleNamespace(status_code=404, json=lambda: {"err": 1})

    fake = types.ModuleType("curl_cffi")
    fake.requests = types.SimpleNamespace(post=post)
    monkeypatch.setitem(sys.modules, "curl_cffi", fake)
    return asked


def test_post_without_buttons_asks_api_by_rest_id(monkeypatch):
    asked = _fake_curl(monkeypatch, {"player1": "https://hgcloud.to/e/lb9q88e9t0d6",
                                     "player2": "https://morencius.com/embed/8jt0rgz6v7m2"})
    page = f"<html><head>{_REST}</head><body><script>{_CFG}</script></body></html>"
    urls = ei._kau_player_urls(page, "https://tv.mypornerleak.com/x/", time.monotonic() + 30)
    assert urls == ["https://hgcloud.to/e/lb9q88e9t0d6", "https://morencius.com/embed/8jt0rgz6v7m2"]
    assert asked[0] == ("19260", "player1") and len(asked) == 5


def test_all_404_is_not_proof_of_missing_video(monkeypatch):
    _fake_curl(monkeypatch, {})
    page = f"{_REST}<script>{_CFG}</script>"
    assert ei._kau_player_urls(page, "https://tv.mypornerleak.com/x/", time.monotonic() + 30) is None


def test_pages_without_kau_are_untouched():
    assert ei._kau_player_urls(f"{_REST}<p>x</p>", "https://example.com/x/", time.monotonic() + 30) is None
