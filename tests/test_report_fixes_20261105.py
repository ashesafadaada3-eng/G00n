"""Zgloszenia z 5.11.2026: kategorie jako osoby, kopie bez scalenia, sceny bez dlugosci."""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace

from app.scheduler.phash_dedup import Side, choose
from app.scheduler.studio_title_dedup import Cand, bare_cast_copy, plan_merges, studio_tokens

_T = datetime(2026, 11, 5, tzinfo=timezone.utc)


def _cand(cid, title, *, studio="s1", name="Tushy", dur=None, rel=None, perfs=(), canon=False, live=1):
    return Cand(
        id=cid, title=title, studio_id=studio, studio_name=name if studio else "",
        studio_slug=name.lower() if studio else "", duration_sec=dur, release_date=rel,
        created_at=_T, perfs=tuple(perfs), canon=canon, live=live,
    )


def _side(sid, title="same title", *, canon=False, live=1, studio=True):
    return Side(id=sid, title_normalized=title, has_studio=studio, created_at=_T, canon=canon, live=live)


def test_bare_name_copy_joins_scene_of_that_day() -> None:
    copy = _cand("a", "Tushy 26 10 18 April Olsen", rel=date(2026, 10, 18))
    full = _cand(
        "b", "Surprise Anal Booty Call", dur=2065, rel=date(2026, 10, 18),
        perfs=("Bruce Venture", "April Olsen"), canon=True, live=6,
    )
    other = _cand("c", "Other Scene", dur=2000, rel=date(2026, 10, 18), perfs=("Eva Generosi",))
    plan = plan_merges([copy, full, other])
    assert [(k.id, [d.id for d in ds]) for k, ds in plan] == [("b", ["a"])]


def test_bare_name_copy_needs_one_candidate() -> None:
    copy = _cand("a", "Tushy 26 10 18 April Olsen", rel=date(2026, 10, 18))
    one = _cand("b", "First", dur=2065, rel=date(2026, 10, 18), perfs=("April Olsen",))
    two = _cand("c", "Second Different", dur=1800, rel=date(2026, 10, 19), perfs=("April Olsen",))
    assert plan_merges([copy, one, two]) == []


def test_bare_name_copy_rejects_extra_words_other_day_and_length() -> None:
    st = studio_tokens("Tushy", "tushy")
    full = _cand("b", "Booty Call", dur=2065, rel=date(2026, 10, 18), perfs=("April Olsen",))
    words = _cand("a", "Tushy 26 10 18 April Olsen Hot Night", rel=date(2026, 10, 18))
    far = _cand("a", "Tushy 26 10 25 April Olsen", rel=date(2026, 10, 25))
    length = _cand("a", "Tushy 26 10 18 April Olsen", rel=date(2026, 10, 18), dur=900)
    partial = _cand("a", "Tushy 26 10 18 April", rel=date(2026, 10, 18))
    for x in (words, far, length, partial):
        assert not bare_cast_copy(x, full, st)


def test_bare_name_ignores_category_listed_as_cast() -> None:
    st = studio_tokens("Tushy", "tushy")
    full = _cand("b", "Booty Call", rel=date(2026, 10, 18), perfs=("Deep Throat",))
    copy = _cand("a", "Tushy 26 10 18 Deep Throat", rel=date(2026, 10, 18))
    assert not bare_cast_copy(copy, full, st, frozenset({"deep throat"}))


def test_orphan_with_studio_bracket_joins_sister_label() -> None:
    orphan = _cand(
        "a", "[BrazzersExxtra] Hello Dolly! The Best Of All Dolled Up", studio="", name="", dur=3038,
    )
    full = _cand(
        "b", "Hello Dolly! The Best Of All Dolled Up", name="Brazzers", dur=3038, rel=date(2026, 11, 4),
        perfs=("Luna Star",), live=8,
    )
    plan = plan_merges([orphan, full])
    assert [(k.id, [d.id for d in ds]) for k, ds in plan] == [("b", ["a"])]


def test_phash_choose_keeps_canon_then_more_sources() -> None:
    keep, drop = choose(_side("a", live=9), _side("b", canon=True))
    assert (keep.id, drop.id) == ("b", "a")
    keep, drop = choose(_side("a", live=1), _side("b", live=5))
    assert (keep.id, drop.id) == ("b", "a")


def test_phash_choose_refuses_two_canon_and_other_episode() -> None:
    assert choose(_side("a", canon=True), _side("b", canon=True)) is None
    assert choose(_side("a", "long con part 2"), _side("b", "long con part 4")) is None


def test_xhamster_title_drops_id_from_slug() -> None:
    from app.connectors.direct_scrapers.xhamster import XHamsterScraper

    x = XHamsterScraper.__new__(XHamsterScraper)
    assert x._title_from_slug("voluptuous-latina-victoria-june-xh0DOH6") == "voluptuous latina victoria june"
    assert x._title_from_slug("stockinged-office-babe-nikki-benz-fuck-3928056") == "stockinged office babe nikki benz fuck"
    assert x._title_from_slug("part-2020-in-review") == "part 2020 in review"
    assert x._title_from_slug("best-of-xhamster") == "best of xhamster"


def test_xmoviesforyou_production_number_is_not_title() -> None:
    from app.connectors.direct_scrapers.xmoviesforyou import parse_alt

    studio, title, names, released = parse_alt("[AssMasterpiece] Rachel Starr, Johnny Castle (32800 / 02.02.2025)")
    assert (studio, title, released) == ("AssMasterpiece", "Rachel Starr, Johnny Castle", date(2025, 2, 2))
    assert names == ["Rachel Starr", "Johnny Castle"]
    assert parse_alt("[XY] Mia Moon (33257 / Remastered)")[1] == "Mia Moon"
    assert parse_alt("[XY] Mia Moon (Real Title / 02.02.2025)")[1] == "Real Title"


def _fake_get(pages):
    def get(url, **_kw):
        return SimpleNamespace(status_code=200, text=pages[url], url=url)
    return get


def test_lulu_length_from_player(monkeypatch) -> None:
    from app.extractors import _fetch, duration_extract as de

    page = '<iframe src="https://luluvdo.com/e/abc123"></iframe>'
    hoster = 'jwplayer("x").setup({sources:[], duration: "2065", image: "y"});'
    # luluvdo.com nie ma DNS, ten sam plik pod lplaygo.com (app/extractors/lulu.py)
    monkeypatch.setattr(_fetch, "browser_get", _fake_get({"https://lplaygo.com/e/abc123": hoster}))
    assert de.embedded_hoster_length(page, "https://latestpornvideo.com/1/") == 2065


def test_hgcloud_gives_nothing_and_costs_no_fetch(monkeypatch) -> None:
    from app.extractors import _fetch, duration_extract as de

    monkeypatch.setattr(_fetch, "browser_get", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert de.embedded_hoster_length('<iframe src="https://hgcloud.to/e/abc"></iframe>', "https://x/1/") is None


def test_porndish_uses_escaped_playmogo_and_refuses_foreign_post(monkeypatch) -> None:
    from app.extractors import _fetch, duration_extract as de

    frame = 'src=\\"https:\\/\\/playmogo.com\\/e\\/abc123\\"'
    file_page = '<div class="length"><i class="x"></i>31:14</div>'
    monkeypatch.setattr(_fetch, "browser_get", _fake_get({"https://playmogo.com/d/abc123": file_page}))
    url = "https://www.porndish.com/porn/some-scene/"
    own = f'<link rel="canonical" href="{url}">{frame}'
    assert de._extract_porndish(own, url) == 31 * 60 + 14
    foreign = f'<link rel="canonical" href="https://www.porndish.com/porn/other/">{frame}'
    assert de._extract_porndish(foreign, url) is None
