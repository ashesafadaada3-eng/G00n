"""Zablokowany listing to nie koniec katalogu (przeglad kodu 2.11.2026)."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from app.connectors.base import RawScene
from app.connectors.direct_scrapers import _browse_base
from app.connectors.direct_scrapers._browse_base import BaseBrowseScraper, ListingUnavailable


class _Res:
    def __init__(self, status: int = 200, text: str = "", url: str = "") -> None:
        self.status_code = status
        self.text = text
        self.url = url

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code} for {self.url}")


_LISTING = '<a href="https://t.example/v/1/">a</a><a href="https://t.example/v/2/">b</a>'


class _Tube(BaseBrowseScraper):
    sitetag = "tube"

    def _listing_url(self, page: int) -> str:
        return f"https://t.example/latest/{page}/"

    def _extract_scene_urls(self, listing_html: str) -> list[str]:
        import re

        return re.findall(r'href="(https://t\.example/v/\d+/)"', listing_html)

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        if "REJECT" in detail_html:
            return None
        return RawScene(external_id=f"tube:{scene_url}", title=detail_html, url=scene_url)


def _serve(monkeypatch, pages: dict[str, _Res]) -> None:
    def fake_get(url, **_kw):
        res = pages.get(url)
        if res is None:
            raise ConnectionError(url)
        return res

    monkeypatch.setattr(_browse_base, "page_get", fake_get)


def _details(text: str = "Scene", status: int = 200) -> dict[str, _Res]:
    return {f"https://t.example/v/{i}/": _Res(status, text) for i in (1, 2)}


def test_blocked_listing_raises(monkeypatch):
    _serve(monkeypatch, {"https://t.example/latest/3/": _Res(403, "nope")})
    with pytest.raises(ListingUnavailable) as e:
        _Tube().crawl_page(3)
    assert not e.value.rejected_only


def test_challenge_page_with_200_raises(monkeypatch):
    page = "<html><head><title>Just a moment...</title></head></html>"
    _serve(monkeypatch, {"https://t.example/latest/3/": _Res(200, page)})
    with pytest.raises(ListingUnavailable):
        _Tube().crawl_page(3)


def test_404_past_end_is_end_but_not_on_page_one(monkeypatch):
    _serve(monkeypatch, {
        "https://t.example/latest/1/": _Res(404, _LISTING),
        "https://t.example/latest/9/": _Res(404, _LISTING),
    })
    assert _Tube().crawl_page(9) == []
    with pytest.raises(ListingUnavailable):
        _Tube().crawl_page(1)


def test_all_details_failed_raises(monkeypatch):
    _serve(
        monkeypatch, {"https://t.example/latest/2/": _Res(200, _LISTING), **_details(status=429)}
    )
    with pytest.raises(ListingUnavailable) as e:
        _Tube().crawl_page(2)
    assert not e.value.rejected_only


def test_all_rejected_is_marked(monkeypatch):
    _serve(monkeypatch, {"https://t.example/latest/2/": _Res(200, _LISTING), **_details("REJECT")})
    with pytest.raises(ListingUnavailable) as e:
        _Tube().crawl_page(2)
    assert e.value.rejected_only


def test_latest_skips_rejected_page_and_raises_on_block(monkeypatch):
    calls = []

    def crawl(self, page):
        calls.append(page)
        if page == 1:
            raise ListingUnavailable("odrzucone", rejected_only=True)
        if page == 2:
            return [RawScene(external_id="tube:x", title="x")]
        return []

    monkeypatch.setattr(_Tube, "crawl_page", crawl)
    assert [s.title for s in _Tube().latest_scenes(max_pages=5)] == ["x"]
    assert calls == [1, 2, 3]

    monkeypatch.setattr(_Tube, "crawl_page", lambda self, page: (_ for _ in ()).throw(
        ListingUnavailable("403")))
    with pytest.raises(ListingUnavailable):
        list(_Tube().latest_scenes(max_pages=5))


def test_latest_block_after_first_pages_keeps_run_alive(monkeypatch):
    """Strona 5 naughtymachinima pada zawsze; swieze sceny weszly, to nie awaria listingu."""
    def crawl(self, page):
        if page == 1:
            return [RawScene(external_id="tube:x", title="x")]
        raise ListingUnavailable("30/30 scen nie pobranych")

    monkeypatch.setattr(_Tube, "crawl_page", crawl)
    assert [s.title for s in _Tube().latest_scenes(max_pages=5)] == ["x"]

    def crawl_none(self, page):
        return [RawScene(external_id="tube:x", title="x")] if page == 1 else None

    monkeypatch.setattr(_Tube, "crawl_page", crawl_none)
    assert [s.title for s in _Tube().latest_scenes(max_pages=5)] == ["x"]

    monkeypatch.setattr(_Tube, "crawl_page", lambda self, page: None)
    with pytest.raises(ListingUnavailable):
        list(_Tube().latest_scenes(max_pages=5))


def test_yesporn_latest_only_rss_page(monkeypatch):
    from app.connectors.direct_scrapers.yesporn import YesPornVipScraper

    calls = []
    monkeypatch.setattr(YesPornVipScraper, "crawl_page", lambda self, page: calls.append(page) or [
        RawScene(external_id=f"y:{page}", title="t")])
    list(YesPornVipScraper().latest_scenes(max_pages=5))
    assert calls == [1]


# ---- deep-crawl ----------------------------------------------------------------------


@pytest.fixture
def deep(monkeypatch, tmp_path):
    from app.scheduler import deep_crawl

    monkeypatch.setattr(deep_crawl, "_state_path", lambda: tmp_path / "state.json")

    @contextmanager
    def fake_scope():
        yield None

    monkeypatch.setattr(deep_crawl, "session_scope", fake_scope)
    monkeypatch.setattr(deep_crawl, "get_or_create_source", lambda *a, **k: SimpleNamespace(id=1))
    processed: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        deep_crawl,
        "_process_scene",
        lambda **kw: processed.append((kw["raw_scene"].external_id, kw["backfill"])),
    )
    monkeypatch.setattr(deep_crawl, "processed", processed, raising=False)
    monkeypatch.setattr(deep_crawl, "monkeypatch", monkeypatch, raising=False)
    return deep_crawl


def _fake(deep, pages):
    """pages: {nr: lista | wyjatek}; brakujace strony = []."""

    class Fake:
        sitetag = "fake"
        latest_pages = None

        def crawl_page(self, page):
            v = pages.get(page, [])
            if isinstance(v, Exception):
                raise v
            return v

    deep.monkeypatch.setattr(deep, "_browse_scrapers", lambda: {"fake": Fake})
    return Fake


def _scene(i):
    return RawScene(external_id=f"fake:{i}", title=str(i))


def test_deep_crawl_blocked_page_keeps_cursor(deep):
    _fake(deep, {1: [_scene(1)], 2: ListingUnavailable("HTTP 403")})
    out = deep.run_deep_crawl(pages_per_run=10)
    st = deep._load_state()["fake"]
    assert out["end"] == 1 and out["failed"]
    assert st["last_page"] == 1 and not st["exhausted"] and not st["swept_once"]
    assert st["fail_streak"] == 1


def test_deep_crawl_gives_up_without_swept_once(deep):
    _fake(deep, {1: ListingUnavailable("HTTP 429")})
    for _ in range(deep._FAILED_RUNS_BEFORE_SKIP):
        deep.run_deep_crawl(pages_per_run=10)
    st = deep._load_state()["fake"]
    assert st["exhausted"] and not st["swept_once"] and st["last_page"] == 0


def test_deep_crawl_end_needs_live_first_page(deep):
    # Strony 2-4 puste, strona 1 tez (zmiana szablonu): bez konca katalogu, kursor wraca.
    _fake(deep, {})
    deep._save_state({"fake": {"last_page": 1}})
    out = deep.run_deep_crawl(pages_per_run=10)
    st = deep._load_state()["fake"]
    assert not out["exhausted"] and out["failed"]
    assert st["last_page"] == 1 and not st["swept_once"]


def test_deep_crawl_real_end_sets_swept_once(deep):
    _fake(deep, {1: [_scene(1)], 2: ListingUnavailable("odrzucone", rejected_only=True)})
    out = deep.run_deep_crawl(pages_per_run=10)
    st = deep._load_state()["fake"]
    assert out["exhausted"] and st["swept_once"] and st["last_page"] == 4


def test_deep_crawl_latest_pages_marks_backfill(deep):
    fake = _fake(deep, {1: [_scene(1)], 2: [_scene(2)]})
    fake.latest_pages = 1
    deep._save_state({"fake": {"swept_once": True}})
    deep.run_deep_crawl(pages_per_run=2)
    assert deep.processed == [("fake:1", False), ("fake:2", True)]


# ---- poszczegolne serwisy -------------------------------------------------------------


def test_xnxx_month_fixed_by_status_for_any_page(monkeypatch):
    from app.connectors.direct_scrapers import xnxx_browse

    cur = date.today().replace(day=1)
    probes = []

    def fake_get(url, **_kw):
        probes.append(url)
        return _Res(500, "", url)

    monkeypatch.setattr(xnxx_browse, "page_get", fake_get)
    s = xnxx_browse.XnxxBrowseScraper()
    prev = (cur - timedelta(days=1)).replace(day=1)
    assert s._listing_url(7) == f"https://www.xnxx.com/best/{prev:%Y-%m}/7"
    assert s._listing_url(8).endswith(f"/best/{prev:%Y-%m}/8")
    assert probes == [f"https://www.xnxx.com/best/{cur:%Y-%m}/1"]

    monkeypatch.setattr(xnxx_browse, "page_get", lambda url, **kw: _Res(429, "", url))
    with pytest.raises(ListingUnavailable):
        xnxx_browse.XnxxBrowseScraper()._listing_url(1)


def test_sxyland_takes_only_main_list_of_that_actor():
    from app.connectors.direct_scrapers.sxyland import _actor_scene_urls

    page = """
    <aside><a href="https://sxyland.com/sidebar-popular-video/">x</a></aside>
    <main id="main" class="site-main">
    <article class="post actors-angela-white actors-gal-ritchie">
      <a href="https://sxyland.com/scene-one/" title="A">
    <article class="post actors-someone-else"><a href="https://sxyland.com/scene-two/" title="B">
    <article class="post actors-angela_white"><a href="https://sxyland.com/scene-three/" title="C">
    </main>
    <footer><a href="https://sxyland.com/feed/">feed</a></footer>
    """
    assert _actor_scene_urls(page, "angela-white") == [
        "https://sxyland.com/scene-one/",
        "https://sxyland.com/scene-three/",
    ]


def test_sxyland_skips_redirected_actor(monkeypatch):
    from app.connectors.direct_scrapers import sxyland

    monkeypatch.setattr(
        sxyland, "page_get",
        lambda url, **kw: _Res(200, "<main id=\"main\"></main>", "https://sxyland.com/some-post/"),
    )
    assert list(sxyland.SxyLandScraper().search("Adriana Lima")) == []


@pytest.mark.parametrize(
    ("name", "kind"),
    [
        ("Alix Lynx", "performer"),
        ("Porno Dan", "performer"),
        ("DD White", "performer"),
        ("Big Tits", "tag"),
        ("Group Sex", "tag"),
        ("FemDom POV", "tag"),
        ("MILF Gonzo", "tag"),
        ("Evil Angel", "studio"),
        ("Reality Kings", "studio"),
        ("Anton Productions", "studio"),
        ("TeamSkeet", "studio"),
        ("Interracial / IR", "tag"),
    ],
)
def test_pornxp_classify(name, kind):
    from app.connectors.direct_scrapers.pornxp import _classify_tag

    assert _classify_tag(name) == kind


def test_porntrex_and_youporn_single_url_form():
    from app.connectors.direct_scrapers.porntrex import canonical_url
    from app.connectors.direct_scrapers.youporn import canonical_path

    assert canonical_url("https://www.porntrex.com/video/123/some-slug/") == (
        "https://porntrex.com/video/123/some-slug"
    )
    assert canonical_url("https://porntrex.com/video/123/some-slug") == (
        "https://porntrex.com/video/123/some-slug"
    )
    assert canonical_path("/watch/55/slug") == "/watch/55/slug/"
    assert canonical_path("/watch/55/slug/?from=related") == "/watch/55/slug/"


def test_movie_listing_failure_fails_run(monkeypatch):
    from app.connectors.freeomovie import FreeoMovieConnector

    c = FreeoMovieConnector()

    def boom(path):
        raise RuntimeError(f"503 for {path}")

    monkeypatch.setattr(c, "_fetch", boom)
    with pytest.raises(RuntimeError):
        list(c.fetch_movies())

    monkeypatch.setattr(c, "_fetch", lambda path: "<html>nic</html>")
    with pytest.raises(RuntimeError):
        list(c.fetch_movies())


def test_movie_listing_404_past_end_is_end(monkeypatch):
    import re

    from app.connectors import yourdailypornmovies
    from app.connectors.yourdailypornmovies import YourDailyPornMoviesConnector

    c = YourDailyPornMoviesConnector()

    def fetch(path):
        if path == "/":
            return "https://x.example/1"
        raise RuntimeError(f"404 for {path}")

    monkeypatch.setattr(c, "_fetch", fetch)
    card = re.compile(r"(?P<url>https://x\.example/\d+)")
    monkeypatch.setattr(yourdailypornmovies, "_CARD_RE", card)
    monkeypatch.setattr(c, "_parse_detail", lambda m, url: url)
    assert list(c.fetch_movies()) == ["https://x.example/1"]


# ---- celowe pominiecia i pusta strona 1 (3.11.2026) ------------------------------------


_YP = "https://yesporn.vip/video/{}/s/"
_YP_TRIM = "<h1 class=\"title\">T</h1><script>video_url: 'https://cdn.example/1_trim.mp4/'</script>"


def _yesporn(monkeypatch, details: dict[int, str]):
    from app.connectors.direct_scrapers.yesporn import YesPornVipScraper

    rss = "".join(f'<a href="{_YP.format(i)}">x</a>' for i in details)
    _serve(monkeypatch, {
        "https://yesporn.vip/rss/": _Res(200, rss),
        **{_YP.format(i): _Res(200, html) for i, html in details.items()},
    })
    return YesPornVipScraper()


def test_yesporn_all_trims_is_not_failure(monkeypatch):
    s = _yesporn(monkeypatch, {1: _YP_TRIM, 2: _YP_TRIM})
    with pytest.raises(ListingUnavailable) as e:
        s.crawl_page(1)
    assert e.value.skipped_only and e.value.rejected_only
    assert list(s.latest_scenes(max_pages=5)) == []
    assert s.skipped == 2


def test_yesporn_trims_plus_parser_reject_still_fails(monkeypatch):
    s = _yesporn(monkeypatch, {1: _YP_TRIM, 2: "<html>bez tytulu</html>"})
    with pytest.raises(ListingUnavailable) as e:
        list(s.latest_scenes(max_pages=5))
    assert e.value.rejected_only and not e.value.skipped_only


def test_yesporn_empty_rss_still_fails(monkeypatch):
    s = _yesporn(monkeypatch, {})
    with pytest.raises(ListingUnavailable):
        list(s.latest_scenes(max_pages=5))


def test_empty_first_page_from_own_crawl_page_fails_unless_skipped(monkeypatch):
    monkeypatch.setattr(_Tube, "crawl_page", lambda self, page: [])
    with pytest.raises(ListingUnavailable):
        list(_Tube().latest_scenes(max_pages=5))

    def skipped_all(self, page):
        self.skipped += 3
        return []

    monkeypatch.setattr(_Tube, "crawl_page", skipped_all)
    t = _Tube()
    assert list(t.latest_scenes(max_pages=5)) == [] and t.skipped == 3


def test_superporn_without_proxy_fails_run():
    from app.connectors.direct_scrapers.superporn import SuperpornScraper

    s = SuperpornScraper()
    s._proxy = None
    with pytest.raises(ListingUnavailable) as e:
        list(s.latest_scenes(max_pages=5))
    assert not e.value.rejected_only


def _ingest_fakes(monkeypatch):
    from app import ingest

    store: dict = {}

    class Sess:
        def add(self, obj):
            store["run"] = obj

        def flush(self):
            store["run"].id = "run-1"

        def get(self, cls, run_id):
            return store["run"]

    @contextmanager
    def scope():
        yield Sess()

    monkeypatch.setattr(ingest, "session_scope", scope)
    monkeypatch.setattr(ingest, "get_or_create_source", lambda *a, **k: SimpleNamespace(id="src"))
    return ingest, store


def test_run_info_lands_in_ingest_runs_errors(monkeypatch):
    from app.models.ingest_run import IngestStatus
    from app.models.source import SourceKind

    ingest, store = _ingest_fakes(monkeypatch)
    ingest.ingest_scenes(
        source_kind=SourceKind.scraper, source_name="s", label="browse-latest:t",
        items=lambda: iter(()), run_info=lambda: {"skipped": 12},
    )
    assert store["run"].status == IngestStatus.success and store["run"].errors == {"skipped": 12}

    def boom():
        raise ListingUnavailable("403")
        yield

    ingest.ingest_scenes(
        source_kind=SourceKind.scraper, source_name="s", label="browse-latest:t",
        items=boom, run_info=lambda: {"skipped": 1},
    )
    assert store["run"].status == IngestStatus.failed
    assert store["run"].errors["message"] == "403" and store["run"].errors["skipped"] == 1


def test_listing_watchdog_ignores_deliberately_skipped_runs():
    from datetime import UTC, datetime

    from app.scheduler.quality_watchdog import check_listing_health

    def run(tag, seen=0, failed=False, skipped=0):
        return SimpleNamespace(
            sitetag=tag, started_at=datetime.now(UTC), seen=seen, new=0, failed=failed,
            note=None, skipped=skipped,
        )

    rows = [
        *(run("skips", skipped=12) for _ in range(3)),
        *(run("empty") for _ in range(3)),
        run("mix", skipped=4), run("mix", failed=True), run("mix"),
    ]

    class Sess:
        def execute(self, *_a, **_k):
            return SimpleNamespace(all=lambda: rows)

    flagged = {x["sitetag"] for x in check_listing_health(Sess())}
    assert flagged == {"empty"}
