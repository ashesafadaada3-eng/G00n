"""Przeglad 2026-11-09: zapas proxy w ekstraktorach (KVS, get_file, TXXX) i budzet resolve."""
from __future__ import annotations

import pathlib
import re
import time

import pytest

from app.extractors import _fetch
from app.extractors._fetch import FetchResult
from app.extractors._models import TubePageError

_CHALLENGE = "<html><head><title>Just a moment...</title></head></html>"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(_fetch, "_challenged_until", {})


class _Resp:
    def __init__(self, status, text):
        self.status_code, self.text = status, text


def _sessions(monkeypatch, by_proxy):
    """by_proxy: {None: (status, text) albo wyjatek, "http://proxy:1": ...}."""
    made = []

    class _Sess:
        def __init__(self, proxy):
            self.proxy = proxy
            made.append(proxy)

        def get(self, url, **_kw):
            out = by_proxy[self.proxy]
            if isinstance(out, Exception):
                raise out
            return _Resp(*out)

    monkeypatch.setattr(_fetch, "_new_session", _Sess)
    return made


def test_page_session_falls_back_to_proxy_and_keeps_proxied_session(monkeypatch):
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    made = _sessions(monkeypatch, {None: (200, _CHALLENGE), "http://proxy:1": (200, "<html>kvs</html>")})
    sess, status, html = _fetch.open_page_session("https://freshporno.org/videos/1/x/", timeout=20, label="t")
    assert (status, html, sess.proxy) == (200, "<html>kvs</html>", "http://proxy:1")
    assert made == [None, "http://proxy:1"]
    # Zapamietany host: od razu przez proxy.
    made.clear()
    _fetch.open_page_session("https://freshporno.org/videos/2/y/", timeout=20, label="t")
    assert made == ["http://proxy:1"]


def test_page_session_404_and_network_error_stay_direct(monkeypatch):
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    made = _sessions(monkeypatch, {None: (404, "nope"), "http://proxy:1": (200, "x")})
    _s, status, html = _fetch.open_page_session("https://www.hdporn.gg/videos/x/", timeout=20, label="t")
    assert (status, html, made) == (404, "", [None])

    made = _sessions(monkeypatch, {None: OSError("reset"), "http://proxy:1": (200, "x")})
    _s, status, _h = _fetch.open_page_session("https://www.hdporn.gg/videos/x/", timeout=20, label="t")
    assert (status, made) == (0, [None])


def test_page_session_both_rejected_returns_direct_and_not_remembered(monkeypatch):
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    _sessions(monkeypatch, {None: (403, "f"), "http://proxy:1": (403, "f")})
    _s, status, _h = _fetch.open_page_session("https://t.example/v/1", timeout=20, label="t")
    assert status == 403 and "t.example" not in _fetch._challenged_until


def test_budget_caps_timeout_and_stops_after_deadline(monkeypatch):
    seen = []

    def fake_cf_get(url, *, timeout, **_kw):
        seen.append(timeout)
        return type("R", (), {"status_code": 200, "text": "ok", "url": url})()

    monkeypatch.setattr(_fetch._cf_requests, "get", fake_cf_get)
    with _fetch.fetch_budget(time.monotonic() + 5):
        _fetch.browser_get("https://a.example/", timeout=60)
    assert 4 < seen[0] <= 5
    with _fetch.fetch_budget(time.monotonic() - 1), pytest.raises(TimeoutError):
        _fetch.browser_get("https://a.example/", timeout=60)
    _fetch.browser_get("https://a.example/", timeout=60)  # poza budzetem bez zmian
    assert seen[-1] == 60


def test_page_get_second_way_gets_only_the_rest(monkeypatch):
    timeouts = []

    def slow_403(url, *, proxy=None, timeout, **_kw):
        timeouts.append((proxy, timeout))
        if proxy is None:
            return FetchResult(403, "f", url)
        return FetchResult(200, "ok", url)

    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    monkeypatch.setattr(_fetch, "browser_get", slow_403)
    clock = iter([100.0, 100.0, 108.0, 108.0, 108.0, 108.0])
    monkeypatch.setattr(_fetch.time, "monotonic", lambda: next(clock, 108.0))
    _fetch.page_get("https://t.example/v/1", timeout=20)
    assert timeouts[0] == (None, 20) and timeouts[1][0] == "http://proxy:1"
    assert timeouts[1][1] == pytest.approx(12.0)


def test_source_getfile_404_is_dead(monkeypatch):
    from app.extractors.tubes import _source_getfile

    monkeypatch.setattr(_source_getfile, "open_page_session", lambda *_a, **_k: (None, 404, ""))
    with pytest.raises(TubePageError):
        _source_getfile.resolve("https://www.hdporn.gg/videos/x/", "https://www.hdporn.gg", sitetag="hdporngg")


def test_txxx_rejected_without_cookie_goes_through_proxy(monkeypatch):
    from app.extractors.tubes import _txxx

    calls = []
    monkeypatch.setattr(_txxx, "_html_proxy", lambda: "http://proxy:1")
    monkeypatch.setattr(_txxx, "browser_get", lambda url, **_k: (calls.append("direct"), FetchResult(403, _CHALLENGE, url))[1])
    monkeypatch.setattr(
        _txxx, "page_get",
        lambda url, *, proxy=None, **_k: (calls.append(proxy), FetchResult(200, "[]", url))[1],
    )
    assert _txxx.extract_hls("https://vjav.com", "https://vjav.com/videos/1/x/", "1", tag="vjav") is None
    assert calls == ["direct", "http://proxy:1"]


def test_extractors_fetch_pages_through_page_get():
    """Strony tubow w ekstraktorach przez page_get albo open_page_session (oba z zapasem
    proxy). browser_get wprost tylko tam, gdzie proxy zaszkodzi albo jest wlasna logika."""
    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "extractors"
    allowed = {
        # Definicja.
        "_fetch.py",
        # Strona hostera: token pliku jest przypiety do IP pobierajacego, przez proxy telefon
        # dostalby 403. Tak samo caly katalog hosters/.
        "hoster.py",
        # xhr i player oddaja adres pliku, przypiecia do IP nie sprawdzalismy.
        "eporner.py",
        "paradisehill.py",
        # Wlasny zapas proxy i strona od telefonu (NeedsPageHtml).
        "perverzija.py",
        "supjav.py",
        # Wyzwanie 429 z ciasteczkiem idzie wprost, page_get dopiero potem.
        "_txxx.py",
    }
    call = re.compile(r"(?<![`\w])browser_get\(")  # wywolanie, nie `browser_get(url)` w opisie
    offenders = [
        p.relative_to(root).as_posix()
        for p in root.rglob("*.py")
        if "hosters" not in p.parts
        and p.name not in allowed
        and call.search(p.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_movie_shares_hoster_file_ignores_scheme_and_www():
    from types import SimpleNamespace

    from app.resolve import movie_resolver as mr

    class _Sess:
        def execute(self, _stmt):
            return SimpleNamespace(scalars=lambda: iter(["https://www.mixdrop.my/e/abc", None]))

    norm = SimpleNamespace(playback_sources=[SimpleNamespace(embed_url="http://mixdrop.my/e/ABC")])
    assert mr.shares_hoster_file(_Sess(), None, norm)
    other = SimpleNamespace(playback_sources=[SimpleNamespace(embed_url="https://mixdrop.my/e/xyz")])
    assert not mr.shares_hoster_file(_Sess(), None, other)
    assert not mr.shares_hoster_file(_Sess(), None, SimpleNamespace(playback_sources=[]))
