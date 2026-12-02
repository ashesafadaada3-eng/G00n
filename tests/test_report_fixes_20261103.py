"""Zgloszenia z 3.11.2026: strony aktora jako sceny, "plik usuniety" u hostera, krotki rdzen tytulu."""
from datetime import UTC, date, datetime
from types import SimpleNamespace

from app.connectors.direct_scrapers import mypornerleak
from app.extractors.duration_extract import dood_file_length, extract_duration_for_origin
from app.scheduler.studio_title_dedup import Cand, same_scene, studio_tokens

_POST_PAGE = (
    '<article class="post-1 post actors-norah-gold actors-norah-juliette">'
    '<a href="https://tv.mypornerleak.com/actor/norah-juliette/" title="Norah Juliette">x</a></article>'
)
_ACTOR_PAGE = (
    '<article class="post-2 post actors-norah-gold">'
    '<a href="https://tv.mypornerleak.com/actor/norah-juliette/" title="Norah Juliette">x</a></article>'
    '<article class="post-3 post actors-norah-gold">'
    '<a href="https://tv.mypornerleak.com/real-scene/" title="Real Scene">x</a></article>'
)


def _search(monkeypatch, page: str, final_url: str) -> list:
    monkeypatch.setattr(
        mypornerleak, "page_get",
        lambda url, timeout=None: SimpleNamespace(status_code=200, text=page, url=final_url),
    )
    return list(mypornerleak.MyPornerLeakScraper().search("Norah Gold"))


def test_redirect_to_single_post_gives_no_scenes(monkeypatch) -> None:
    assert _search(monkeypatch, _POST_PAGE, "https://tv.mypornerleak.com/some-post/") == []


def test_actor_links_are_not_scenes(monkeypatch) -> None:
    scenes = _search(monkeypatch, _ACTOR_PAGE, "https://tv.mypornerleak.com/actor/norah-gold/")
    assert [s.title for s in scenes] == ["Real Scene"]


_DOOD_PAGE = '<div class="length"> <i class="fad fa-clock mr-1"></i> {} </div> <span class="mx-2"></span>'


def test_dood_file_length() -> None:
    assert dood_file_length(_DOOD_PAGE.format("31:14")) == 1874
    assert dood_file_length(_DOOD_PAGE.format("1:02:03")) == 3723
    assert dood_file_length(_DOOD_PAGE.format("0:00")) is None
    assert dood_file_length(_DOOD_PAGE.format("00:00")) is None
    assert dood_file_length("<div>Not Found</div>") is None


def test_xmoviesforyou_takes_length_from_file_page(monkeypatch) -> None:
    seen: list[str] = []

    def fake_get(url, timeout=None, follow_redirects=True, **_kw):
        seen.append(url)
        return SimpleNamespace(status_code=200, text=_DOOD_PAGE.format("38:54"))

    monkeypatch.setattr("app.extractors._fetch.browser_get", fake_get)
    post = '<a href="https://dood.to/d/abc123" target="_blank"><a href="https://streamtape.com/v/x">'
    assert extract_duration_for_origin("tube:xmoviesforyoucom", post, "https://x/") == 2334
    assert seen == ["https://dood.to/d/abc123"]
    assert extract_duration_for_origin("tube:xmoviesforyoucom", '<a href="https://m1xdrop.bz/f/x">', "https://x/") is None


def _cand(cid: str, title: str, **kw) -> Cand:
    base = dict(
        studio_id="s", studio_name="Evil Angel", studio_slug="evil-angel", duration_sec=None,
        release_date=date(2026, 11, 2), created_at=datetime(2026, 11, 2, tzinfo=UTC),
        perfs=("Lilith Grace",), canon=False, live=1,
    )
    return Cand(id=cid, title=title, **{**base, **kw})


_ST = studio_tokens("Evil Angel", "evil-angel")


def test_short_core_merges_with_same_person_same_week() -> None:
    a = _cand("a", "[EvilAngel] Lilith Grace (Gaping & Deepthroat A2M)")
    b = _cand("b", "26 11 02 Lilith Grace Gaping and Deepthroat A2M")
    c = _cand("c", "Lilith Grace - Gaping & Deepthroat A2M", duration_sec=2180,
              perfs=("Lilith Grace", "Rex Johnson", "Mark Wood"))
    assert same_scene(a, b, _ST) and same_scene(a, c, _ST) and same_scene(b, c, _ST)


def test_short_core_needs_real_dates_and_shared_person() -> None:
    a = _cand("a", "Lilith Grace - Gaping & Deepthroat A2M")
    assert not same_scene(a, _cand("b", "Lilith Grace Gaping Deepthroat A2M", release_date=None), _ST)
    assert not same_scene(a, _cand("c", "Lilith Grace Gaping Deepthroat A2M", release_date=date(2026, 1, 1)), _ST)
    assert not same_scene(a, _cand("d", "Lilith Grace Gaping Deepthroat A2M", release_date=date(2026, 10, 1)), _ST)
    assert not same_scene(a, _cand("e", "Gaping Deepthroat A2M", perfs=("Someone Else",)), _ST)
    assert not same_scene(a, _cand("f", "Gaping Deepthroat A2M", perfs=()), _ST)
