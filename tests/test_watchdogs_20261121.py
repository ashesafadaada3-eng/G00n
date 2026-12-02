"""Watchdogi jakosci 21.11.2026: xhamster (GOON-8K, GOON-D0), latestpornvideo (GOON-BQ)."""
from __future__ import annotations

from app.connectors.direct_scrapers.xhamster import XHamsterScraper
from app.extractors.duration_extract import extract_duration_for_origin


def test_duration_from_long_video_entity():
    # Pierwszy "}" obiektu daleko za "duration": stary wzorzec (do "}" w 600 znakach) nie pasowal.
    filler = ",".join(f'"k{i}":"{"x" * 40}"' for i in range(30))
    html = (
        '"resolution":[320,240],"sponsor":0},"videoEntity":{"id":2755423,"playbackVideoId":null,'
        f'"type":"video","isVr":false,"duration":2555,"title":"Ruby",{filler},"thumb":{{"a":1}}}}'
    )
    url = "https://xhamster.com/videos/ruby-eaton-watching-my-wife-being-used-2755423"
    assert extract_duration_for_origin("tube:xhamstercom", html, url) == 2555


def test_duration_skips_other_video_id():
    html = '"videoEntity":{"id":111,"duration":30,"title":"obcy"}'
    url = "https://xhamster.com/videos/ktos-2755423"
    assert extract_duration_for_origin("tube:xhamstercom", html, url) is None


def test_duration_not_taken_from_nested_object():
    # Duration za zagniezdzonym obiektem moze nalezec do niego, wiec wolimy nic.
    html = '"videoEntity":{"id":2755423,"related":{"id":5,"duration":99},"duration":120}'
    url = "https://xhamster.com/videos/ktos-2755423"
    assert extract_duration_for_origin("tube:xhamstercom", html, url) is None


def test_thumbnails_with_plain_and_escaped_slashes():
    x = XHamsterScraper.__new__(XHamsterScraper)
    plain = (
        '{"id":28974586,"duration":1103,"pageURL":"https://xhamster.com/videos/pov-anal-xhodpGt",'
        '"thumbURL":"https://ic-vt-nss.xhcdn.com/a/N2E/526x298.201.webp","imageURL":"x"}'
    )
    escaped = (
        '"pageURL":"https:\\/\\/xhamster.com\\/videos\\/milf-5866037",'
        '"thumbURL":"https:\\/\\/ic-vt-nss.xhcdn.com\\/a\\/Y2Z\\/526x298.3.webp"'
    )
    got = x._thumbnail_map(plain + escaped)
    assert got == {
        "https://xhamster.com/videos/pov-anal-xhodpGt": "https://ic-vt-nss.xhcdn.com/a/N2E/526x298.201.webp",
        "https://xhamster.com/videos/milf-5866037": "https://ic-vt-nss.xhcdn.com/a/Y2Z/526x298.3.webp",
    }


def test_lplaygo_embed_counts_as_lulu_for_duration():
    # latestpornvideo od 17.11.2026 osadza tylko lplaygo.com (watchdog GOON-BQ).
    from app.extractors.duration_extract import _LULU_EMBED_RE

    assert _LULU_EMBED_RE.search('<iframe src="https://lplaygo.com/e/tc415amai3ar"')
    assert _LULU_EMBED_RE.search("https://luluvdo.com/e/abc123")
    assert not _LULU_EMBED_RE.search("https://lplaygo.com/d/abc123")


def test_youporn_duration_from_ldjson_not_next_button():
    # GOON-B4 (22.11.2026): sceny z wyszukiwania youporna nie maja dlugosci, kolejka bierze ja
    # z JSON-LD strony. Fragment prawdziwej strony /watch/531700/; "304" to przycisk nastepnego filmu.
    html = (
        '<meta property="video:duration" content="276" />'
        '<script type="application/ld+json">{"@context":"http:\\/\\/schema.org","@graph":['
        '{"@type":"VideoObject","name":"BFF\'s Rosalie And Gigi Sharing Big Cock",'
        '"uploadDate":"2011-02-24T04:45:55+00:00","duration":"PT276S",'
        '"embedUrl":"https:\\/\\/www.youporn.com\\/embed\\/531700\\/"}]}</script>'
        '"title":"Teen girl playing with her pussy","button":{"enabled":true,"duration":"304"}'
    )
    url = "https://www.youporn.com/watch/531700/bffs-rosalie-and-gigi-sharing-big-cock/"
    assert extract_duration_for_origin("tube:youporncom", html, url) == 276
    assert extract_duration_for_origin("tube:youporncom", '"button":{"duration":"304"}', url) is None
