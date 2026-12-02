"""Sygnaly smierci i budzety czasu ekstraktorow (przeglad kodu 2.11.2026).

HosterDead / TubePageError(404/410) oznacza zrodlo martwe na stale, wiec chwilowe
problemy (zmiana HTML, 429, 5xx, timeout) musza dawac None. Testy bez sieci.
"""
import itertools
import json

import pytest

from app.extractors._fetch import FetchResult
from app.extractors._models import HosterDead, TubePageError


# --- _ytdlp ---------------------------------------------------------------------------

def _ytdlp_raising(monkeypatch, message):
    import yt_dlp
    from yt_dlp.utils import DownloadError

    class _FakeYDL:
        def __init__(self, *_a, **_k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, *_a, **_k):
            raise DownloadError(message)

    monkeypatch.setattr(yt_dlp, "YoutubeDL", _FakeYDL)
    from app.extractors.tubes import _ytdlp
    return _ytdlp.extract("https://www.youporn.com/watch/1/x/")


@pytest.mark.parametrize("message", [
    "ERROR: [YouPorn] 1: Video unavailable",
    "ERROR: [YouPorn] 1: YouPorn says: This page is not available at the moment.",
    "ERROR: [XVideos] x: Unable to download webpage: HTTP Error 503: Service Unavailable",
    "ERROR: [YouPorn] 1: Unable to download JSON metadata: HTTP Error 404: Not Found",
])
def test_ytdlp_transient_is_none(monkeypatch, message):
    assert _ytdlp_raising(monkeypatch, message) is None


@pytest.mark.parametrize("message,status", [
    ("ERROR: [XVideos] x: Unable to download webpage: HTTP Error 404: Not Found (caused by <HTTPError 404>)", 404),
    ("ERROR: [XNXX] x: Unable to download webpage: HTTP Error 410: Gone", 410),
    ("ERROR: [YouPorn] 1: YouPorn says: This video has been removed due to a violation of our Terms", 410),
])
def test_ytdlp_page_gone_is_dead(monkeypatch, message, status):
    with pytest.raises(TubePageError) as e:
        _ytdlp_raising(monkeypatch, message)
    assert e.value.status_code == status


# --- _kvs.resolve_plain_get_file -------------------------------------------------------

_FLASH = (
    "var flashvars = {video_url: 'https://www.porntrex.com/get_file/1/aa/1/1.mp4/',"
    " video_url_text: '480p', video_alt_url: 'https://www.porntrex.com/get_file/1/bb/1/1_720p.mp4/',"
    " video_alt_url_text: '720p', video_alt_url2: 'https://www.porntrex.com/get_file/1/cc/1/1_1080p.mp4/',"
    " video_alt_url2_text: '1080p'};"
)
_NO_PLAYER = (
    '<style>.no-player{color:red}</style><div class="no-player" style="background: black">'
    '<span class="message">Sorry, this video was deleted per copyright owner request.</span></div>'
)


class _FailingSession:
    def __init__(self):
        self.calls = 0

    def get(self, *_a, **_k):
        self.calls += 1
        raise TimeoutError("cdn")


def _plain(monkeypatch, html, session=None):
    from app.extractors.tubes import _kvs
    monkeypatch.setattr(_kvs, "open_page_session", lambda *_a, **_k: (session, 200, html))
    return _kvs.resolve_plain_get_file("https://www.porntrex.com/video/1/x", base_url="https://www.porntrex.com",
                                       label="porntrex")


def test_kvs_deleted_player_is_dead(monkeypatch):
    with pytest.raises(HosterDead):
        _plain(monkeypatch, "<html>" + _NO_PLAYER + "</html>")


def test_kvs_removal_words_elsewhere_do_not_kill(monkeypatch):
    comments = "<div class='comment'>this video was deleted on the other site, no longer available</div>"
    out = _plain(monkeypatch, "<html>" + comments + _FLASH + "</html>")
    assert out and len(out) == 3
    # Bez flashvars i bez bloku playera: chwilowe (np. strona posrednia), nie martwe.
    assert _plain(monkeypatch, "<html><style>.no-player{}</style>" + comments + "</html>") is None


def test_kvs_getfile_stops_after_two_fails(monkeypatch):
    session = _FailingSession()
    out = _plain(monkeypatch, "<html>" + _FLASH + "</html>", session=session)
    assert session.calls == 2
    assert [s.quality for s in out] == ["1080p", "720p", "480p"]
    assert all("/get_file/" in s.link for s in out)


# --- sxyprn ----------------------------------------------------------------------------

_SX_DEAD = (
    "<html><head><title>Post Not Found [6ab6c4986ee99] - SexyPorn</title></head><body>"
    "<span class='page_message'>Post Not Found</span>"
    "<span style='display:none' class='vidsnfo' data-vnfo='[]'></span></body></html>"
)
_SX_LIVE = (
    "<html><head><title>Clip - SexyPorn</title></head><body>"
    "<div class='comment'>first link said Post Not Found, this one works</div>"
    "<span class='vidsnfo' data-vnfo='{\"68bf520fb699a\":\"/cdn/s16/a/b/1700000000/123/456.vid\"}'></span>"
    "</body></html>"
)


def _sxyprn(monkeypatch, html):
    from app.extractors.tubes import sxyprn
    monkeypatch.setattr(sxyprn, "fetch_tube_html", lambda *_a, **_k: html)
    return sxyprn.extract("https://sxyprn.com/post/68bf520fb699a.html")


def test_sxyprn_deleted_post_is_dead(monkeypatch):
    with pytest.raises(HosterDead):
        _sxyprn(monkeypatch, _SX_DEAD)


def test_sxyprn_marker_in_comment_does_not_kill(monkeypatch):
    out = _sxyprn(monkeypatch, _SX_LIVE)
    assert out and out[0].link.startswith("https://sxyprn.com/cdn8/")
    no_player = "<html><title>x</title><p>Post Not Found in a comment</p></html>"
    assert _sxyprn(monkeypatch, no_player) is None


# --- hoster.extract_stream_from_hoster ---------------------------------------------------

def _hoster(monkeypatch, html):
    from app.extractors import hoster
    monkeypatch.setattr(hoster, "browser_get", lambda url, **_k: FetchResult(200, html, url))
    monkeypatch.setattr(hoster, "_try_ytdlp_hoster", lambda *_a, **_k: None)
    return hoster.extract_stream_from_hoster("https://somehoster.example/e/abc", referer="https://t.example/")


def test_hoster_not_found_with_player_is_not_dead(monkeypatch):
    page = (
        "<div id='err' style='display:none'>Video not found</div>"
        "<script>jwplayer('v').setup({sources: [{file: 'https://cdn.example/v/master.m3u8?t=1'}]})</script>"
    )
    assert _hoster(monkeypatch, page) == "https://cdn.example/v/master.m3u8?t=1"
    # Player bez adresu (zmiana markupu): chwilowe, nie martwe.
    assert _hoster(monkeypatch, "<video id='v'></video><p>Video not found</p>") is None


def test_hoster_not_found_without_player_is_dead(monkeypatch):
    with pytest.raises(HosterDead):
        _hoster(monkeypatch, "<html><h1>File was deleted</h1></html>")


# --- seekplayer_engine -------------------------------------------------------------------

def _encrypt(payload: dict) -> str:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    from app.extractors.hosters import seekplayer_engine as se
    padder = padding.PKCS7(128).padder()
    data = padder.update(json.dumps(payload).encode()) + padder.finalize()
    enc = Cipher(algorithms.AES(se._KEY), modes.CBC(se._IV)).encryptor()
    return (enc.update(data) + enc.finalize()).hex()


def _seek(monkeypatch, api, verify_status=502):
    from app.extractors.hosters import seekplayer_engine as se

    def fake_get(url, **_k):
        if "/api/v1/video" in url:
            if isinstance(api, Exception):
                raise api
            return api
        return FetchResult(verify_status, "#EXTM3U\n" if verify_status == 200 else "bad gateway", url)

    monkeypatch.setattr(se, "browser_get", fake_get)
    return se.extract("https://galaxy.upns.online/#abc123")


def test_seekplayer_api_404_is_dead(monkeypatch):
    with pytest.raises(HosterDead):
        _seek(monkeypatch, FetchResult(404, "", "x"))


@pytest.mark.parametrize("api,verify", [
    (TimeoutError("api"), 200),
    (FetchResult(429, "slow down", "x"), 200),
    (FetchResult(200, _encrypt({"title": "no streams here"}), "x"), 200),
    (FetchResult(200, _encrypt({"error": "busy"}), "x"), 200),
    (FetchResult(200, _encrypt({"source": "https://1.2.3.4/v4/t/1/master.m3u8"}), "x"), 502),
    (FetchResult(200, _encrypt({"source": "https://1.2.3.4/v4/t/1/master.m3u8"}), "x"), 429),
])
def test_seekplayer_transient_is_none(monkeypatch, api, verify):
    assert _seek(monkeypatch, api, verify_status=verify) is None


def test_seekplayer_live_source(monkeypatch):
    api = FetchResult(200, _encrypt({"source": "https://1.2.3.4/v4/t/1/master.m3u8"}), "x")
    out = _seek(monkeypatch, api, verify_status=200)
    assert out and out[0].link == "https://1.2.3.4/v4/t/1/master.m3u8"


# --- _embed_iframe -----------------------------------------------------------------------

class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


def test_embed_stage0_getfile_goes_to_phone(monkeypatch):
    from app.extractors import hoster
    from app.extractors.tubes import _embed_iframe as ei
    page = (
        "<script>kt_player('kt_player', {license_code: '$1'})</script>"
        "<iframe src='https://luluvid.com/e/abc'></iframe>"
    )
    monkeypatch.setattr(hoster, "_try_ytdlp_hoster",
                        lambda *_a, **_k: "https://t.example/get_file/1/aa/1/1.mp4/?rnd=1")
    monkeypatch.setattr(ei, "extract_stream_from_hoster", lambda *_a, **_k: None)
    out = ei.extract("https://t.example/v/1/", page_html=page)
    assert out and all(s.type == "hoster" for s in out)
    assert out[0].link == "https://lplaygo.com/e/abc"  # martwa domena lulu, patrz lulu.py


def test_embed_stage0_direct_keeps_fallbacks(monkeypatch):
    from app.extractors import hoster
    from app.extractors.tubes import _embed_iframe as ei
    page = (
        "<script>kt_player('kt_player', {license_code: '$1'})</script>"
        "<iframe src='https://luluvid.com/e/abc'></iframe>"
    )
    monkeypatch.setattr(hoster, "_try_ytdlp_hoster", lambda *_a, **_k: "https://cdn.example/x/master.m3u8")
    out = ei.extract("https://t.example/v/1/", page_html=page)
    assert out[0].type == "m3u8"
    assert [s.link for s in out[1:]] == ["https://lplaygo.com/e/abc", "https://t.example/v/1/"]


def test_embed_budget_hands_rest_to_phone(monkeypatch):
    from app.extractors.tubes import _embed_iframe as ei
    clock = _Clock()
    monkeypatch.setattr(ei, "time", clock)
    calls = []

    def slow_hoster(url, *, referer, timeout):
        calls.append((url, timeout))
        clock.now += 12.0  # kazdy hoster zjada 12 s
        return None

    monkeypatch.setattr(ei, "extract_stream_from_hoster", slow_hoster)
    page = "".join(f"<iframe src='https://h{i}.example/e/abc{i}'></iframe>" for i in range(7))
    out = ei.extract("https://t.example/v/1/", page_html=page)
    assert len(calls) < 7
    assert all(t <= ei._CANDIDATE_TIMEOUT for _u, t in calls)
    assert [s.link for s in out][:7] == [f"https://h{i}.example/e/abc{i}" for i in range(7)]
    assert all(s.type == "hoster" for s in out)


# --- supjav, pornbusy, fullvideosporn, xanimeporn, _fetch ---------------------------------

def test_supjav_page_fetch_respects_deadline(monkeypatch):
    from app.extractors.tubes import supjav
    clock = _Clock()
    monkeypatch.setattr(supjav, "time", clock)
    tried = []

    def challenge(url, *, timeout, proxy):
        tried.append(timeout)
        clock.now += timeout  # wiszace proxy
        return FetchResult(200, "cf challenge", url)

    monkeypatch.setattr(supjav, "browser_get", challenge)
    supjav.fetch_supjav_html("https://supjav.com/1.html", proxy="http://p", timeout=10.0, tries=20,
                             deadline=clock.now + 27.0)
    assert len(tried) == 3 and sum(tried) <= 27.0


def test_pornbusy_upload18_goes_to_phone(monkeypatch):
    from app.extractors.tubes import pornbusy
    page = '<meta itemprop="embedURL" content="https://upload18.com/play/index/f8a20aa0f56d">'
    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: page)

    def boom(*_a, **_k):
        raise AssertionError("upload18 nie moze isc przez resolve na VPS")

    monkeypatch.setattr(pornbusy, "extract_stream_from_hoster", boom)
    out = pornbusy.extract("https://pornbusy.com/x/")
    assert out[0].type == "hoster" and out[0].link.startswith("https://upload18.com/")


def test_pornbusy_media_embed_is_not_downloaded(monkeypatch):
    from app.extractors.tubes import pornbusy
    page = '<meta itemprop="embedURL" content="https://cdn.save.moe/s12/HrUWq.webm">'
    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: page)
    monkeypatch.setattr(pornbusy, "extract_stream_from_hoster",
                        lambda *_a, **_k: pytest.fail("plik nie moze isc przez generyczny hoster"))
    monkeypatch.setattr(pornbusy, "_media_location", lambda url, **_k: "https://s12.amvideo.cfd/HrUWq.webm")
    out = pornbusy.extract("https://pornbusy.com/x/")
    assert out[0].type == "mp4" and out[0].link == "https://s12.amvideo.cfd/HrUWq.webm"
    monkeypatch.setattr(pornbusy, "_media_location", lambda url, **_k: None)
    assert pornbusy.extract("https://pornbusy.com/x/") is None


def test_pornbusy_ip_token_goes_to_phone(monkeypatch):
    from app.extractors.tubes import pornbusy
    page = '<meta itemprop="embedURL" content="https://newhost.example/e/abc">'
    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: page)
    monkeypatch.setattr(pornbusy, "extract_stream_from_hoster",
                        lambda *_a, **_k: "https://cdn.newhost.example/hls/x.m3u8?i=203.0.113.0/24&t=1")
    out = pornbusy.extract("https://pornbusy.com/x/")
    assert out[0].type == "hoster" and out[0].link == "https://newhost.example/e/abc"


class _Resp:
    def __init__(self, status, text="", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}
        self.closed = False

    def close(self):
        self.closed = True


def test_fullvideosporn_getfile_stream_and_relative_location(monkeypatch):
    from app.extractors.tubes import _txxx, fullvideosporn
    seen = {}

    class _Session:
        cookies = {}

        def get(self, url, *, headers, timeout, allow_redirects, stream=False):
            if "videofile.php" in url:
                return _Resp(200, json.dumps([{"format": "_lq.mp4", "video_url": "x"}]))
            seen.update(stream=stream, range=headers.get("Range"))
            seen["resp"] = _Resp(302, headers={"location": "/t=1/v/1.mp4"})
            return seen["resp"]

    monkeypatch.setattr(fullvideosporn, "_new_session", _Session)
    monkeypatch.setattr(_txxx, "decode_video_url", lambda _v: "https://sextu1.znvcdn.com/get_file/1/a/1.mp4")
    out = fullvideosporn.extract("https://fullvideosporn.com/video/123/x/")
    assert out[0].link == "https://sextu1.znvcdn.com/t=1/v/1.mp4"
    assert seen["stream"] is True and seen["range"] == "bytes=0-1" and seen["resp"].closed


def test_xanimeporn_without_redirect_is_none(monkeypatch):
    import httpx

    from app.extractors.tubes import xanimeporn
    monkeypatch.setattr(xanimeporn, "fetch_tube_html", lambda *_a, **_k: "<body class='postid-69951'>")

    def fail(*_a, **_k):
        raise httpx.ConnectTimeout("x")

    monkeypatch.setattr(xanimeporn.httpx, "get", fail)
    assert xanimeporn.extract("https://xanimeporn.com/x/") is None


def test_fetch_tube_html_total_budget(monkeypatch):
    import time as real_time

    from app.extractors import _fetch
    clock = _Clock()
    monkeypatch.setattr(real_time, "monotonic", clock.monotonic)
    monkeypatch.setattr(real_time, "sleep", lambda s: setattr(clock, "now", clock.now + s))
    timeouts = []

    def hang(url, *, headers, timeout, follow_redirects):
        timeouts.append(timeout)
        clock.now += timeout
        raise TimeoutError("hang")

    monkeypatch.setattr(_fetch, "browser_get", hang)
    with pytest.raises(TimeoutError):
        _fetch.fetch_tube_html("https://t.example/v/1", timeout=60.0)
    assert timeouts == [60.0]

    # Szybkie 503 dalej dostaja wszystkie proby.
    statuses = itertools.chain([503, 503], itertools.repeat(200))
    monkeypatch.setattr(_fetch, "browser_get",
                        lambda url, **_k: FetchResult(next(statuses), "x" * 600, url))
    assert _fetch.fetch_tube_html("https://t.example/v/1", timeout=60.0) == "x" * 600
