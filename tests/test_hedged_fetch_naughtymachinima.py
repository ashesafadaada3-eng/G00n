"""GOON-DT 1.12.2026: strona sceny naughtymachinimy wisi 40 s bez bajtu, wprost zjadalo budzet resolve."""
from __future__ import annotations

import threading
import time

import pytest

from app.extractors import _fetch
from app.extractors._fetch import FetchResult

_PAGE = "<html>" + "x" * 600 + "</html>"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(_fetch, "_challenged_until", {})
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")


def _fake(calls, direct_delay, direct_result=None, release=None):
    def get(url, *, proxy=None, timeout=60.0, **_kw):
        calls.append(proxy)
        if proxy:
            return FetchResult(200, "proxy" + _PAGE, url)
        if release is not None:
            release.wait(timeout)
            raise TimeoutError("curl: (28) Operation timed out")
        time.sleep(direct_delay)
        return direct_result or FetchResult(200, "direct" + _PAGE, url)

    return get


def test_hanging_direct_is_hedged_through_proxy(monkeypatch):
    calls, release = [], threading.Event()
    monkeypatch.setattr(_fetch, "browser_get", _fake(calls, 0, release=release))
    t = time.monotonic()
    res = _fetch.page_get("https://www.naughtymachinima.com/video/1/x", timeout=30, hedge_after=0.2)
    release.set()
    assert res.text.startswith("proxy")
    assert time.monotonic() - t < 5
    assert calls == [None, "http://proxy:1"]
    # Wiszaca strona to nie blokada adresu, host nie idzie potem od razu przez proxy.
    assert "www.naughtymachinima.com" not in _fetch._challenged_until


def test_fast_direct_does_not_touch_proxy(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "browser_get", _fake(calls, 0))
    res = _fetch.page_get("https://www.naughtymachinima.com/video/1/x", timeout=30, hedge_after=2)
    assert res.text.startswith("direct")
    assert calls == [None]


def test_slow_direct_still_wins_when_proxy_fails(monkeypatch):
    calls = []

    def get(url, *, proxy=None, **_kw):
        calls.append(proxy)
        if proxy:
            raise ConnectionError("proxy down")
        time.sleep(0.4)
        return FetchResult(200, "direct" + _PAGE, url)

    monkeypatch.setattr(_fetch, "browser_get", get)
    res = _fetch.page_get("https://www.naughtymachinima.com/video/1/x", timeout=30, hedge_after=0.1)
    assert res.text.startswith("direct")
    assert calls == [None, "http://proxy:1"]


def test_rejected_direct_goes_to_proxy_and_is_remembered(monkeypatch):
    calls = []
    monkeypatch.setattr(
        _fetch, "browser_get", _fake(calls, 0, direct_result=FetchResult(403, "<html>no</html>", "u"))
    )
    res = _fetch.page_get("https://www.naughtymachinima.com/video/1/x", timeout=30, hedge_after=5)
    assert res.text.startswith("proxy")
    assert calls == [None, "http://proxy:1"]
    assert "www.naughtymachinima.com" in _fetch._challenged_until


def test_both_fail_raises(monkeypatch):
    def get(url, *, proxy=None, **_kw):
        raise TimeoutError("curl: (28)")

    monkeypatch.setattr(_fetch, "browser_get", get)
    with pytest.raises(TimeoutError):
        _fetch.page_get("https://www.naughtymachinima.com/video/1/x", timeout=30, hedge_after=0.05)


def test_budget_reaches_hedge_threads(monkeypatch):
    """Watki dostaja kopie kontekstu, wiec `_capped` w browser_get widzi budzet resolve."""
    seen = []

    def get(url, *, proxy=None, timeout=60.0, **_kw):
        seen.append(_fetch._capped(timeout))
        return FetchResult(200, _PAGE, url)

    monkeypatch.setattr(_fetch, "browser_get", get)
    with _fetch.fetch_budget(time.monotonic() + 3):
        _fetch.page_get("https://www.naughtymachinima.com/video/1/x", timeout=60, hedge_after=1)
    assert seen and seen[0] <= 3


def test_extractor_uses_hedge(monkeypatch):
    from app.extractors.tubes import naughtymachinima

    got = {}

    def fake_fetch(url, *, timeout, hedge_after=None):
        got["hedge_after"] = hedge_after
        return (
            "<source src=\"https://videos.naughtymachinima.com/media/videos/h264/1_720p.mp4\" "
            "type='video/mp4' label='720p' res='720'/>"
        )

    monkeypatch.setattr(naughtymachinima, "fetch_tube_html", fake_fetch)
    out = naughtymachinima.extract("https://www.naughtymachinima.com/video/1/x")
    assert out and out[0].quality == "720p"
    assert got["hedge_after"] == naughtymachinima._HEDGE_AFTER_SEC
