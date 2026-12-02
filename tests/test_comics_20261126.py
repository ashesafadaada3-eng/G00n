"""Komiksy z allporncomic i novelcrow: parser Madara i klucz deduplikacji (26.11.2026)."""
from __future__ import annotations

from app.comics.madara import SITES, original_image, parse_chapter_pages, parse_comic, parse_listing
from app.comics.resolver import artists_of, title_core

_NC_PAGE = """
<div class="post-title"><h1><span class="manga-title-badges hot">HOT</span> Lucia (GTA6) [Rocner]</h1></div>
<div class="rating-post-id" data-post="31892"></div>
<div class="summary_image"><a href="#"><img width="175" height="238" data-src="https://novelcrow.com/wp-content/uploads/2023/09/Lucia-175x238.webp" src="https://novelcrow.com/wp-content/themes/madara/images/dflazy.jpg"></a></div>
<div class="post-content_item"><div class="summary-heading"><h5>Rank</h5></div><div class="summary-content"> N/A, it has 25.7K views </div></div>
<div class="post-content_item"><div class="summary-heading"><h5>Characters</h5></div><div class="summary-content"><div class="author-content"><a href="https://novelcrow.com/comic-author/lucia-caminos/" rel="tag">Lucia Caminos</a></div></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>Artist(s)</h5></div><div class="summary-content"><div class="artist-content"><a href="https://novelcrow.com/comic-artist/rocner/" rel="tag">Rocner</a></div></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>Genre(s)</h5></div><div class="summary-content"><div class="genres-content"><a href="https://novelcrow.com/comic-genre/big-ass/" rel="tag">Big Ass</a>, <a href="https://novelcrow.com/comic-genre/shemale/" rel="tag">Shemale</a></div></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>Type</h5></div><div class="summary-content"> Western </div></div>
<div class="post-content_item"><div class="summary-heading"><h5>Parodies</h5></div><div class="summary-content"><div class="tags-content"><a href="https://novelcrow.com/comic-tag/grand-theft-auto/" rel="tag">Grand Theft Auto</a></div></div></div>
<div class="post-content_item"><div class="summary-heading"><h5>Status</h5></div><div class="summary-content"> Completed </div></div>
<div class="summary__content "><div class='ai-viewports'><div>ad</div></div><p>Lucia &amp; friends.</p></div>
<ul class="main version-chap">
<li class="wp-manga-chapter    "><a href="https://novelcrow.com/comic/lucia-gta6-rocner/2-lucia-part-2-rocner/">2 . Lucia - Part 2</a>
<span class="chapter-release-date"><i>March 3, 2026</i></span></li>
<li class="wp-manga-chapter    "><a href="https://novelcrow.com/comic/lucia-gta6-rocner/1-lucia-part-1-rocner/">1 . Lucia - Part 1</a>
<span class="chapter-release-date"><i>2 days ago</i></span></li>
</ul>
"""

_APC_CHAPTER = """
<div class="reading-content">
<img id="image-0" data-src="
 https://cdn.allporncomic.com/wp-content/uploads/WP-manga/data/manga_x/abc/001.jpg " class="wp-manga-chapter-img img-responsive lazyload effect-fade">
<img id="image-1" src=" https://cdn.allporncomic.com/wp-content/uploads/WP-manga/data/manga_x/abc/002.jpg" class="wp-manga-chapter-img">
<img src="https://ads.example/banner.gif">
</div>
"""


def test_parse_novelcrow_comic():
    pc = parse_comic(SITES["novelcrow"], "https://novelcrow.com/comic/lucia-gta6-rocner/", _NC_PAGE)
    assert pc.title == "Lucia (GTA6) [Rocner]"
    assert pc.external_id == "31892"
    assert pc.cover_url == "https://novelcrow.com/wp-content/uploads/2023/09/Lucia-175x238.webp"
    assert pc.artists == ["Rocner"] and pc.characters == ["Lucia Caminos"]
    assert pc.genres == ["Big Ass", "Shemale"] and pc.parodies == ["Grand Theft Auto"]
    assert pc.kind == "Western" and pc.status == "Completed"
    assert pc.description == "Lucia & friends."
    assert pc.views == 25_700
    # najstarszy rozdzial pierwszy
    assert [c.position for c in pc.chapters] == [0, 1]
    assert pc.chapters[0].url.endswith("/1-lucia-part-1-rocner/")
    assert pc.chapters[1].released_at.isoformat() == "2026-03-03"


def test_chapter_pages_skip_ads_and_trim():
    assert parse_chapter_pages(_APC_CHAPTER) == [
        "https://cdn.allporncomic.com/wp-content/uploads/WP-manga/data/manga_x/abc/001.jpg",
        "https://cdn.allporncomic.com/wp-content/uploads/WP-manga/data/manga_x/abc/002.jpg",
    ]


def test_listing_skips_feed_and_listing_root():
    html = ('<a href="https://novelcrow.com/comic/feed/">x</a><a href="https://novelcrow.com/comic/">all</a>'
            '<a href="https://novelcrow.com/comic/empress-order-agious/">e</a>'
            '<a href="https://novelcrow.com/comic/empress-order-agious/">e again</a>')
    assert parse_listing(SITES["novelcrow"], html) == ["https://novelcrow.com/comic/empress-order-agious/"]


def test_title_core_and_artist_fallback():
    assert title_core("Lucia (GTA6) [Rocner]") == "lucia"
    assert title_core("Slutty Moms [BlackNWhiteComics]") == "slutty moms"
    assert title_core("Toon Sluts - Porn Comic") == "toon sluts"
    pc = parse_comic(SITES["allporncomic"], "https://allporncomic.com/porncomic/x/",
                     '<div class="post-title"><h1>Au Naturel [Pegasus Smith]</h1></div>')
    assert artists_of(pc) == ["Pegasus Smith"]


def test_original_image():
    assert original_image("https://x/2019/06/SM-1-193x278.jpg") == "https://x/2019/06/SM-1.jpg"
    assert original_image("https://x/a/001.webp") == "https://x/a/001.webp"


def test_duplicate_chapter_links_kept_once():
    page = ('<div class="post-title"><h1>Misc Sets [Rro]</h1></div>'
            '<li class="wp-manga-chapter"><a href="https://allporncomic.com/porncomic/m/2-x/">2</a></li>'
            '<li class="wp-manga-chapter"><a href="https://allporncomic.com/porncomic/m/1-x/">1</a></li>'
            '<li class="wp-manga-chapter"><a href="https://allporncomic.com/porncomic/m/1-x/">1 again</a></li>')
    pc = parse_comic(SITES["allporncomic"], "https://allporncomic.com/porncomic/m/", page)
    assert [c.url.rsplit("/", 2)[-2] for c in pc.chapters] == ["1-x", "2-x"]
    assert [c.position for c in pc.chapters] == [0, 1]


def test_novelcrow_images_go_through_chrome_proxy():
    from app.api.comics import _img
    from app.api.stream_proxy import parse_token

    assert _img("https://cdn.allporncomic.com/a/001.jpg") == "https://cdn.allporncomic.com/a/001.jpg"
    out = _img("https://novelcrow.com/wp-content/uploads/x/001---Image.webp")
    assert out.startswith("/proxy/img/") and out.endswith(".webp")
    token = out.split("/")[3]
    payload = parse_token(token)
    assert payload["u"].endswith("001---Image.webp") and payload.get("i")
    assert _img(None) is None


def test_comics_with_minors_are_blocked():
    from app.comics.madara import ParsedComic
    from app.comics.resolver import depicts_minors

    base = dict(origin="allporncomic", url="https://x/", title="T [A]")
    assert depicts_minors(ParsedComic(**base, genres=["Shotacon"]))
    assert depicts_minors(ParsedComic(**base, genres=["Oppai Loli"]))
    assert depicts_minors(ParsedComic(**base, tags=["lolicon"]))
    assert depicts_minors(ParsedComic(**base, parodies=["Codename: Kids Next Door"]))
    # nazwy wlasne z "kid" w parodii albo postaci zostaja (gra, bohater dorosly)
    assert not depicts_minors(ParsedComic(**base, parodies=["Kid Icarus"], characters=["Kid Flash"]))
    assert not depicts_minors(ParsedComic(**base, genres=["MILF", "Schoolgirl Uniform", "Big Tits"]))
