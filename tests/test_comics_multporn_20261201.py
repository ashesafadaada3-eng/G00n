"""multporn.net: strona komiksu, lista, skladanie serii z czesci, blokada nieletnich (1.12.2026)."""
from __future__ import annotations

import pytest

from app.comics import multporn
from app.comics.madara import ComicGone
from app.comics.resolver import depicts_minors

B = "https://multporn.net"
_IMG = B + "/sites/default/files/styles/juicebox_medium/public/comics/others/kinkymation_mother_nikola_4"


def _page(title: str, *, prev: str | None = None, nxt: str | None = None, sections=("Others",),
          user_tags=(), tags=("Furry", "Creampie"), node_id: int = 40882) -> str:
    def field(name: str, label: str, names) -> str:
        if not names:
            return ""
        items = "".join(f'<li class="taxonomy-term-reference-{i}"><a href="/x/{i}">{n}</a></li>' for i, n in enumerate(names))
        return (f'<div class="field field-name-{name} field-type-taxonomy-term-reference field-label-inline clearfix">'
                f'<h3 class="field-label">{label}: </h3><ul class="links inline">{items}</ul></div>')

    switch = ""
    if prev:
        switch += f'<a href="{prev}" class="section-switcher-l">Previous: x</a>'
    if nxt:
        switch += f'<a href="{nxt}?r=1" class="section-switcher-r">Next: y</a>'
    return f"""
<meta property="og:image" content="{B}/sites/default/files/styles/juicebox_1500x1500/public/com_preview/mother_nikola_4_cover.png?itok=olL5k6M8" />
<meta name="dcterms.date" content="2026-11-30T17:45-05:00" />
<h1 class="title" id="page-title">
          {title}        </h1>
<article id="node-{node_id}" class="node node-comics node-full clearfix" role="article">
{field("field-author", "Author", ["Kinkymation"])}{field("field-com-group", "Section", list(sections))}
<a class="simple-mode-switcher" href="/node/40882/8/simple">Switch to alternative gallery</a><div class="field field-name-field-com-pages field-type-image field-label-hidden"><div class="field-items"><div class="field-item even"><div class="juicebox-parent">
<div id="field--node--40882--field-com-pages--full" class="juicebox-container">
<noscript>
<p class="jb-image"><img src="{_IMG}/mom_nikola_04_cover.png?itok=dNSV2teL" alt="" /><br/></p>
<p class="jb-image"><img src="{_IMG}/mom_nikola_04_pg00.png?itok=6H6kr-K7&amp;x=1" alt="" /><br/></p>
</noscript>
</div></div>
</div></div></div><div class="section-switcher clearfix">{switch}</div>
{field("field-category", "Tags", list(tags))}{field("field-user-tags", "User tags", list(user_tags))}
"""


def test_parse_node():
    n = multporn.parse_node(B + "/comics/mother_nikola_4", _page("Mother Nikola 4", prev="/comics/mother_nikola_3",
                                                                 user_tags=["Goth"]))
    assert n.title == "Mother Nikola 4" and n.node_id == "40882"
    assert n.artists == ["Kinkymation"] and n.sections == ["Others"] and n.tags == ["Furry", "Creampie"]
    assert n.user_tags == ["Goth"]
    assert n.released_at.isoformat() == "2026-11-30"
    assert n.pages == [f"{_IMG}/mom_nikola_04_cover.png?itok=dNSV2teL", f"{_IMG}/mom_nikola_04_pg00.png?itok=6H6kr-K7&x=1"]
    assert n.cover_url == B + "/sites/default/files/styles/search_comics/public/com_preview/mother_nikola_4_cover.png"
    assert n.prev_url == B + "/comics/mother_nikola_3" and n.next_url is None


def test_parse_listing_only_comics():
    html = """
  <div class="views-field views-field-title">        <strong class="field-content"><a href="/comics/say_no_for_me">Say No</a></strong>  </div>
  <div class="views-field views-field-title">        <strong class="field-content"><a href="/hentai_manga/too_hot">Too Hot</a></strong>  </div>
  <div class="views-field views-field-title">        <strong class="field-content"><a href="/comics/ivys_heat_mishap?r=1">Ivy</a></strong>  </div>
  <div class="views-field views-field-title">        <strong class="field-content"><a href="/comics/say_no_for_me">Say No</a></strong>  </div>
"""
    assert multporn.parse_listing(html) == [B + "/comics/say_no_for_me", B + "/comics/ivys_heat_mishap"]


@pytest.mark.parametrize(("titles", "expected"), [
    (["Mother Nikola 1", "Mother Nikola 2", "Mother Nikola 3", "Mother Nikola 4"], "Mother Nikola"),
    (["Mother Nikola", "Mother Nikola 2"], "Mother Nikola"),
    (["Air Nation Today Vol 1", "Air Nation Today Vol. 2"], "Air Nation Today"),
    (["Road to Threesome"], "Road to Threesome"),
    (["The Pact Part 1", "The Pact Part 2"], "The Pact"),
    # bez wspolnego poczatku: pierwsza czesc bez numeru
    (["A Night 1", "Another Day 2"], "A Night"),
])
def test_series_title(titles, expected):
    assert multporn.series_title(titles) == expected


def _fake_site(monkeypatch, pages: dict[str, str]) -> list[str]:
    calls: list[str] = []

    def fetch(url, timeout=30.0):
        calls.append(url)
        if url not in pages:
            raise ComicGone(url)
        return pages[url]

    monkeypatch.setattr(multporn, "fetch", fetch)
    multporn._cache.clear()
    return calls


def test_series_from_any_part(monkeypatch):
    u = [f"{B}/comics/mother_nikola_{i}" for i in (1, 2, 3)]
    calls = _fake_site(monkeypatch, {
        u[0]: _page("Mother Nikola 1", nxt="/comics/mother_nikola_2", node_id=1),
        u[1]: _page("Mother Nikola 2", prev="/comics/mother_nikola_1", nxt="/comics/mother_nikola_3",
                    sections=("Others", "Ongoing"), node_id=2),
        u[2]: _page("Mother Nikola 3", prev="/comics/mother_nikola_2", node_id=3, tags=("Furry", "Big Tits")),
    })
    pc = multporn.SITE.fetch_comic(u[2])
    assert pc.url == u[0] and pc.external_id == "1" and pc.title == "Mother Nikola"
    assert [c.url for c in pc.chapters] == u and [c.position for c in pc.chapters] == [0, 1, 2]
    assert pc.chapters[1].title == "Mother Nikola 2" and len(pc.chapters[2].page_urls) == 2
    assert pc.status == "OnGoing" and pc.parodies == [] and pc.kind == "Western"
    assert pc.genres == ["Furry", "Creampie", "Big Tits"] and pc.artists == ["Kinkymation"]
    # druga czesc z tego samego przebiegu nie pobiera stron jeszcze raz
    n_calls = len(calls)
    assert multporn.SITE.fetch_comic(u[1]).url == u[0]
    assert len(calls) == n_calls


def test_series_missing_part_and_cycle(monkeypatch):
    a, b = f"{B}/comics/a_2", f"{B}/comics/b"
    _fake_site(monkeypatch, {
        a: _page("A 2", prev="/comics/a_1_removed", nxt="/comics/b"),
        b: _page("B", prev="/comics/a_2", nxt="/comics/a_2"),
    })
    pc = multporn.SITE.fetch_comic(b)
    assert [c.url for c in pc.chapters] == [a, b]


def test_section_mapping_and_minor_tags():
    n = multporn.Node(url=B + "/comics/x", title="X", sections=["Marvel", "Furry", "Crossovers"],
                      tags=["Oral"], user_tags=["Young"])
    pc = multporn.to_comic([n])
    assert pc.parodies == ["Marvel"] and pc.genres == ["Oral", "Furry"]
    assert pc.tags == [] and pc.check_only_tags == ["Young"]
    assert depicts_minors(pc)
    pc.check_only_tags = ["Young love", "Goth"]
    assert not depicts_minors(pc)
    pc.genres = ["Mini Girl"]
    assert depicts_minors(pc)
    pc.genres, pc.parodies = [], ["Codename: Girls Next Door"]
    assert depicts_minors(pc)


@pytest.mark.parametrize(("parody", "blocked"), [
    ("The Loud House", True), ("Loud House", True), ("Gravity Falls", True),
    ("Dexter's Laboratory", True), ("The Fairly OddParents", True), ("South Park", True),
    ("Steven Universe", True), ("Kim Possible", True), ("Teen Titans", True), ("Ben 10", True),
    ("Avatar: The Last Airbender", True), ("Pokemon", False), ("Naruto", False), ("Kid Icarus", False),
    ("Boruto: Naruto Next Generations", True), ("Boruto", True), ("Spy x Family", True),
])
def test_kids_cartoon_parodies_blocked(parody, blocked):
    pc = multporn.to_comic([multporn.Node(url=B + "/comics/x", title="X", sections=[parody])])
    assert depicts_minors(pc) is blocked


def test_kids_cartoon_from_tags_only_when_long():
    pc = multporn.to_comic([multporn.Node(url=B + "/comics/x", title="X", tags=["The Loud House"])])
    assert depicts_minors(pc)
    pc = multporn.to_comic([multporn.Node(url=B + "/comics/x", title="X", tags=["Arthur"])])
    assert not depicts_minors(pc)
    pc = multporn.to_comic([multporn.Node(url=B + "/comics/x", title="X", tags=["Ben 10"])])
    assert depicts_minors(pc)
