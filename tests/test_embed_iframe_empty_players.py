import pytest

from app.extractors._models import HosterDead
from app.extractors.tubes import _embed_iframe

_TABS = (
    "<div class='servideo'>"
    "<span class=\"change-video c-aktif\" data-embed=\"{a}\">Player 01</span>"
    "<span class=\"change-video\" data-embed=\"{b}\">Player 02</span></div>"
)


def test_all_empty_player_tabs_is_dead():
    with pytest.raises(HosterDead):
        _embed_iframe.extract("https://tv.example.com/x/", page_html=_TABS.format(a="", b=""))


def test_page_without_tabs_falls_back_to_page():
    out = _embed_iframe.extract("https://tv.example.com/x/", page_html="<html><body>player</body></html>")
    assert out and out[0].type == "hoster"


# Stary wpis latestpornvideo (GOON-99): w miejscu playera reklama, obok baner a-ads.
_AD_PLAYER = (
    "<iframe width='900' height='500' src='https://blubberlog.com/pgfzbbcmjk?key=abc123'"
    " allowfullscreen='true'></iframe>"
    "<iframe data-aa='1' src='//acceptable.a-ads.com/1/?size=Adaptive'></iframe>"
)


def test_ad_in_player_slot_is_dead():
    with pytest.raises(HosterDead):
        _embed_iframe.extract("https://t.example/56600/", page_html=_AD_PLAYER)


def test_ad_next_to_real_player_is_not_dead(monkeypatch):
    monkeypatch.setattr(_embed_iframe, "extract_stream_from_hoster", lambda *_a, **_k: None)
    page = _AD_PLAYER + "<iframe src='https://luluvdo.com/e/abc123'></iframe>"
    out = _embed_iframe.extract("https://t.example/56600/", page_html=page)
    # luluvdo.com nie ma DNS, ten sam plik pod lplaygo.com (app/extractors/lulu.py)
    assert [s.link for s in out] == ["https://lplaygo.com/e/abc123", "https://t.example/56600/"]


# mypornerleak od 19.11.2026: przyciski z data-player, adresy ramek z POST /wp-json/kau/v1/stream.
_KAU = (
    '<div id="kauvideo" data-post-id="228318"><div class="vi-on"></div><div class="servideo">'
    '<span class="change-video c-aktif" data-player="player1">Player 01</span>'
    '<span class="change-video" data-player="player2">Player 02</span></div></div>'
    r'<script id="kau-v-script">const kauCfg={"api":"https:\/\/tv.example.com\/wp-json\/kau\/v1\/stream",'
    '"nonce":"e44f4e2180"};(function() {})();</script>'
)


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _fake_api(monkeypatch, answers):
    import curl_cffi.requests as cf

    calls = []

    def post(url, *, data, headers, **_kw):
        calls.append((url, data, headers["X-WP-Nonce"]))
        return answers[len(calls) - 1]

    monkeypatch.setattr(cf, "post", post)
    monkeypatch.setattr(_embed_iframe, "extract_stream_from_hoster", lambda *_a, **_k: None)
    return calls


def test_kau_api_gives_player_frames(monkeypatch):
    calls = _fake_api(monkeypatch, [
        _Resp(200, {"u": "https://luluvids.top/e/qakng0j5kzvj"}),
        _Resp(200, {"u": "https://morencius.com/embed/xawx08zxj4ch"}),
    ])
    out = _embed_iframe.extract("https://tv.example.com/x/", page_html=_KAU)
    assert calls[0] == ("https://tv.example.com/wp-json/kau/v1/stream",
                        '{"id": "228318", "p": "player1"}', "e44f4e2180")
    assert [s.link for s in out] == [
        "https://luluvids.top/e/qakng0j5kzvj",
        "https://morencius.com/embed/xawx08zxj4ch",
        "https://tv.example.com/x/",
    ]


def test_kau_api_without_any_url_is_dead(monkeypatch):
    _fake_api(monkeypatch, [_Resp(200, {"u": ""}), _Resp(200, {})])
    with pytest.raises(HosterDead):
        _embed_iframe.extract("https://tv.example.com/x/", page_html=_KAU)


def test_kau_api_error_falls_back_to_page(monkeypatch):
    _fake_api(monkeypatch, [_Resp(403, None), _Resp(403, None)])
    out = _embed_iframe.extract("https://tv.example.com/x/", page_html=_KAU)
    assert [s.link for s in out] == ["https://tv.example.com/x/"]


# siska.tv od 30.11.2026: przyciski kauvideo, ale ramki z POST /api/stream.php, nonce jednorazowy
# i zwiazany z ciasteczkiem sesji (GOON-DS).
def _siska_page(nonce):
    return (
        '<div id="kauvideo" class="video-wrapper" data-post-id="232413"><div class="servideo">'
        '<button type="button" class="change-video c-aktif" data-player="player1">Player 01</button>'
        '<button type="button" class="change-video " data-player="player2">Player 02</button>'
        "</div></div><script>\n    window.__PLAYER_CFG__ = {\n        api: '/api/stream.php',\n"
        f"        nonce: '{nonce}'\n    }};\n</script>"
    )


class _HtmlResp(_Resp):
    def __init__(self, status, text):
        super().__init__(status, None)
        self.text = text


class _FakeSession:
    def __init__(self, answers):
        self.answers, self.posts = answers, []

    def get(self, url, **_kw):
        return _HtmlResp(200, _siska_page("aa11"))

    def post(self, url, *, data, headers, **_kw):
        self.posts.append((url, data, headers["X-Stream-Nonce"]))
        return self.answers[len(self.posts) - 1]


def _fake_stream_api(monkeypatch, answers):
    sess = _FakeSession(answers)
    monkeypatch.setattr(_embed_iframe, "_new_session", lambda _px: sess)
    monkeypatch.setattr(_embed_iframe, "extract_stream_from_hoster", lambda *_a, **_k: None)
    return sess


def test_stream_api_chains_nonce_in_one_session(monkeypatch):
    sess = _fake_stream_api(monkeypatch, [
        _Resp(200, {"url": "https://lplaygo.com/e/f8p5bx9dz7w3", "nextNonce": "bb22"}),
        _Resp(200, {"url": "https://playmogo.com/e/1hygza9sfgd7", "nextNonce": "cc33"}),
    ])
    page = "https://siska.tv/video.php?videoID=232413"
    # HTML z fetch_tube_html ma inny nonce niz sesja, liczy sie ten ze strony pobranej sesja.
    out = _embed_iframe.extract(page, page_html=_siska_page("ffee00"))
    assert sess.posts == [
        ("https://siska.tv/api/stream.php", '{"postId": 232413, "player": "player1"}', "aa11"),
        ("https://siska.tv/api/stream.php", '{"postId": 232413, "player": "player2"}', "bb22"),
    ]
    links = [s.link for s in out]
    assert "https://lplaygo.com/e/f8p5bx9dz7w3" in links
    assert "https://playmogo.com/e/1hygza9sfgd7" in links
    assert links[-1] == page


def test_stream_api_without_any_url_is_dead(monkeypatch):
    _fake_stream_api(monkeypatch, [_Resp(200, {"url": "", "nextNonce": "bb22"}), _Resp(200, {"nextNonce": "x"})])
    with pytest.raises(HosterDead):
        _embed_iframe.extract("https://siska.tv/video.php?videoID=1", page_html=_siska_page("aa11"))


def test_stream_api_challenge_falls_back_to_page(monkeypatch):
    _fake_stream_api(monkeypatch, [_Resp(403, None), _Resp(403, None)])
    page = "https://siska.tv/video.php?videoID=1"
    out = _embed_iframe.extract(page, page_html=_siska_page("aa11"))
    assert [s.link for s in out] == [page]
