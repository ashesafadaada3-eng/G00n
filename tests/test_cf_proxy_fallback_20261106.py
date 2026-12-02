"""Sentry 6.11.2026: fullporner i porndish daly VPS-owi wyzwanie Cloudflare (GOON-BE, GOON-BD)."""
from __future__ import annotations

import pytest

from app.extractors import _fetch
from app.extractors._fetch import FetchResult
from app.scheduler import duration_backfill as db

_CHALLENGE = "<html><head><title>Just a moment...</title></head></html>"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(_fetch, "_challenged_until", {})
    monkeypatch.setattr(db, "_paused_until", {})


def _fake(calls, direct_text):
    def get(url, *, proxy=None, **_kw):
        calls.append((url, proxy))
        return FetchResult(200 if proxy else 403, "<html>ok</html>" if proxy else direct_text, url)

    return get


def test_challenge_goes_through_proxy_and_host_remembered(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    monkeypatch.setattr(_fetch, "browser_get", _fake(calls, _CHALLENGE))
    assert _fetch.page_get("https://fullporner.com/watch/a").text == "<html>ok</html>"
    assert calls == [("https://fullporner.com/watch/a", None), ("https://fullporner.com/watch/a", "http://proxy:1")]
    calls.clear()
    _fetch.page_get("https://fullporner.com/watch/b")
    assert calls == [("https://fullporner.com/watch/b", "http://proxy:1")]
    calls.clear()
    # Inny host dalej najpierw wprost.
    _fetch.page_get("https://other.example/v/1")
    assert calls[0] == ("https://other.example/v/1", None)


def test_plain_403_retried_via_proxy_and_not_remembered_when_proxy_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    # porndish: gole 403 bez strony wyzwania, przez proxy 200.
    monkeypatch.setattr(_fetch, "browser_get", _fake(calls, "<html>forbidden</html>"))
    assert _fetch.page_get("https://www.porndish.com/porn/x/").status_code == 200
    assert "www.porndish.com" in _fetch._challenged_until

    calls.clear()

    def both_403(url, *, proxy=None, **_kw):
        calls.append((url, proxy))
        return FetchResult(403, "<html>gone</html>", url)

    monkeypatch.setattr(_fetch, "browser_get", both_403)
    assert _fetch.page_get("https://t.example/v/1").status_code == 403
    assert calls == [("https://t.example/v/1", None), ("https://t.example/v/1", "http://proxy:1")]
    assert "t.example" not in _fetch._challenged_until


def test_no_proxy_configured_stays_direct(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: None)
    monkeypatch.setattr(_fetch, "browser_get", _fake(calls, _CHALLENGE))
    assert _fetch.page_get("https://t.example/v/1").status_code == 403
    assert calls == [("https://t.example/v/1", None)]


def test_fullporner_player_iframe_on_own_domain():
    from app.extractors.tubes import fullporner

    old = '<iframe src="//xiaoshenke.net/video/4458723/14"></iframe>'
    new = ('<iframe width="100%" height="315" src="//fullporner.com/player/accc1b3b46664e4340/13" '
           'sandbox="allow-same-origin allow-scripts"></iframe>')
    assert fullporner._IFRAME_RE.search(old).groups() == ("4458723", "14")
    assert fullporner._IFRAME_RE.search(new).groups() == ("accc1b3b46664e4340", "13")


def test_fullporner_extract_new_player(monkeypatch):
    from app.extractors.tubes import fullporner

    page = '<iframe src="//fullporner.com/player/accc1b3b46664e4340/13"></iframe>'
    monkeypatch.setattr(fullporner, "fetch_tube_html", lambda *_a, **_k: page)
    out = fullporner.extract("https://fullporner.com/watch/6aec721f18092b583a0c340b")
    # 13 = 8 + 4 + 1: 1080, 720, 360; id wspak.
    assert [s.link for s in out] == [
        "https://xiaoshenke.net/vid/0434e46664b3b1ccca/1080",
        "https://xiaoshenke.net/vid/0434e46664b3b1ccca/720",
        "https://xiaoshenke.net/vid/0434e46664b3b1ccca/360",
    ]


def test_backfill_challenge_is_blocked_not_attempt(monkeypatch):
    monkeypatch.setattr(_fetch, "page_get", lambda url, **_k: FetchResult(403, _CHALLENGE, url))
    sid, dur, gone, blocked = db._fetch_one(("s1", "https://www.porndish.com/porn/x/", "tube:porndishcom"))
    assert (dur, gone, blocked) == (None, False, True)
    monkeypatch.setattr(_fetch, "page_get", lambda url, **_k: FetchResult(404, "", url))
    assert db._fetch_one(("s1", "https://t.example/v/1", "tube:xvideoscom"))[1:] == (None, True, False)


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _Session:
    def __init__(self, remaining):
        self.remaining = remaining
        self.quotas = {}

    def execute(self, stmt, params):
        if "GROUP BY origin" in str(stmt):
            return _Rows(self.remaining)
        self.quotas[params["origin"]] = params["quota"]
        return _Rows([(f"{params['origin']}-{i}", "u", params["origin"]) for i in range(params["quota"])])


def test_take_batch_caps_porndish_and_skips_paused(monkeypatch):
    s = _Session([("tube:porndishcom", 38000), ("tube:latestpornvideocom", 9000)])
    db._take_batch(s, batch=500)
    assert s.quotas == {"tube:porndishcom": 20, "tube:latestpornvideocom": 480}

    db._paused_until["tube:porndishcom"] = float("inf")
    s = _Session([("tube:porndishcom", 38000), ("tube:latestpornvideocom", 9000)])
    db._take_batch(s, batch=500)
    assert s.quotas == {"tube:latestpornvideocom": 500}


def test_remembered_host_falls_back_to_direct(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://proxy:1")
    _fetch._challenged_until["www.porndish.com"] = float("inf")

    def proxy_403(url, *, proxy=None, **_kw):
        calls.append((url, proxy))
        return FetchResult(403 if proxy else 200, "<html>x</html>", url)

    monkeypatch.setattr(_fetch, "browser_get", proxy_403)
    assert _fetch.page_get("https://www.porndish.com/porn/a/").status_code == 200
    assert calls == [("https://www.porndish.com/porn/a/", "http://proxy:1"), ("https://www.porndish.com/porn/a/", None)]


def test_porndish_plain_url_first_nc_only_for_foreign(monkeypatch):
    from app.extractors.tubes import porndish

    own = '<link rel="canonical" href="https://www.porndish.com/porn/a-b/">'
    foreign = '<link rel="canonical" href="https://www.porndish.com/porn/other/">'
    asked = []
    monkeypatch.setattr(porndish, "fetch_tube_html", lambda url, **_k: (asked.append(url), own)[1])
    html, used = porndish.fetch_post("https://www.porndish.com/porn/a-b/", timeout=10)
    assert used == "https://www.porndish.com/porn/a-b/" and asked == [used]

    asked.clear()
    pages = iter([foreign, own])
    monkeypatch.setattr(porndish, "fetch_tube_html", lambda url, **_k: (asked.append(url), next(pages))[1])
    html, used = porndish.fetch_post("https://www.porndish.com/porn/a-b/", timeout=10)
    assert "nc=" in used and html == own and len(asked) == 2


def _run_with(monkeypatch, rows, results):
    from contextlib import contextmanager

    class _S:
        def execute(self, *_a, **_k):
            return None

    @contextmanager
    def scope():
        yield _S()

    monkeypatch.setattr(db, "session_scope", scope)
    monkeypatch.setattr(db, "_take_batch", lambda _s, batch: rows)
    by_id = dict(zip([r[0] for r in rows], results))
    monkeypatch.setattr(db, "_fetch_one", lambda row: (row[0], *by_id[row[0]]))
    return db.run_duration_backfill(batch=len(rows))


def test_single_blocked_page_is_plain_miss(monkeypatch):
    rows = [(f"s{i}", "u", "tube:porndishcom") for i in range(10)]
    results = [(None, False, True)] + [(600, False, False)] * 9
    out = _run_with(monkeypatch, rows, results)
    assert out["blocked"] == 0 and out["missed"] == 1 and out["filled"] == 9
    assert "tube:porndishcom" not in db._paused_until


def test_mostly_blocked_origin_paused_without_attempts(monkeypatch):
    rows = [(f"s{i}", "u", "tube:porndishcom") for i in range(6)] + [("x1", "u", "tube:xvideoscom")]
    results = [(None, False, True)] * 4 + [(None, False, False)] * 2 + [(None, False, True)]
    out = _run_with(monkeypatch, rows, results)
    assert out["blocked"] == 4 and out["missed"] == 3
    assert "tube:porndishcom" in db._paused_until and "tube:xvideoscom" not in db._paused_until


def test_explicit_proxy_is_forced(monkeypatch):
    calls = []
    monkeypatch.setattr(_fetch, "_html_proxy", lambda: "http://auto:1")
    monkeypatch.setattr(_fetch, "browser_get", _fake(calls, _CHALLENGE))
    _fetch.page_get("https://www.porndoe.com/sitemap_videos.xml", proxy="http://fixed:2")
    assert calls == [("https://www.porndoe.com/sitemap_videos.xml", "http://fixed:2")]


def test_scrapers_fetch_through_page_get():
    """Scrapery biora strony przez page_get (zapas przez proxy), poza dwoma z wlasna logika."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "app" / "connectors"
    own_logic = {"tubepornclassic.py", "fullvideosporn.py"}
    offenders = [
        p.name for p in root.rglob("*.py")
        if p.name not in own_logic and "browser_get(" in p.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_edge_filter_tags_parsed():
    from app.api.clips import _parse_filter_tags

    assert _parse_filter_tags(None) == []
    assert _parse_filter_tags(" Anal, pov,,anal ,") == ["anal", "pov"]
    assert len(_parse_filter_tags(",".join(f"t{i}" for i in range(30)))) == 10
    assert _parse_filter_tags("x" * 65) == []
