"""Sceny xtapes.la (12.11.2026): REST WordPressa, studio z odtwarzacza vp, dlugosc z HLS."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.connectors.direct_scrapers.xtapes import _key, clean_title, studio_name
from app.extractors.hosters import vplayer


def _cast(*names: str) -> set[str]:
    return {_key(n) for n in names}


@pytest.mark.parametrize(
    ("vp_title", "categories", "cast", "studio"),
    [
        # Konkretna strona z odtwarzacza wygrywa z siecia z kategorii.
        ("PublicAgent - Salome Salvi - Filipino Student Loves Thick Cock", ["[FakeHub]"], ("Salome Salvi",), "PublicAgent"),
        ("[ReptyleLabs] Madison Wilde \u2013 Concept She Likes It Rough #2", ["[TeamSkeet]"], ("Madison Wilde",), "ReptyleLabs"),
        ("Private - Serena Gomes, a savage debut in a gangbang", ["[Private]"], ("Serena Gomes",), "Private"),
        # "Obsada - Tytul" i tytul bez separatorow: studio z kategorii albo brak.
        ("Sumiko Smile - Mine Tour Turns Dirty", ["Big Cock"], ("Sumiko Smile",), None),
        ("Milfy Penny Barber Sexy Milf Anal Fuck", ["[Milfy]", "Anal"], ("Penny Barber",), "Milfy"),
        ("Some Long Scene Title - Kayla Storme", ["[BangBros]"], ("Kayla Storme",), "BangBros"),
        (None, ["Big Tits", "[DDF] / [PornWorld]"], (), "PornWorld"),
        (None, ["[Blacked / BlackedRAW]"], (), "Blacked"),
    ],
)
def test_studio_name(vp_title, categories, cast, studio):
    assert studio_name(vp_title, categories, _cast(*cast)) == studio


@pytest.mark.parametrize(
    ("title", "studio", "cast", "expected"),
    [
        ("Two Brats Beg For Her Strap \u2013 Codi Vore, Chantal Danielle, Skyla Sun", "Brazzers",
         ("Codi Vore", "Chantal Danielle", "Skyla Sun"), "Two Brats Beg For Her Strap"),
        ("Shame4k \u2013 Keri Love, Sam Bourne \u2013 Crimes of Perversion", "Shame4k", ("Keri Love", "Sam Bourne"),
         "Crimes of Perversion"),
        ("Crash And Burn! \u2013 Episode 2 \u2013 Ally Berry, Annistar, Filou Fitt", "DigitalPlayground",
         ("Ally Berry", "Annistar", "Filou Fitt"), "Crash And Burn! - Episode 2"),
        ("Kelly Stafford, Victoria Nova, Alleggra \u2013 Rocco Siffredi and Kelly’s Budapest Adventure", "RoccoSiffredi",
         ("Kelly Stafford", "Victoria Nova", "Alleggra", "Rocco Siffredi"), "Rocco Siffredi and Kelly’s Budapest Adventure"),
        ("Reina O’Hara \u2013 The Woman Behind Madam Mori", None, ("Reina Ohara",), "The Woman Behind Madam Mori"),
        ("Big Ass Puerto Rican Gizelle Gia Gets Rimmed by Filou Fitt", "PornBox", ("Filou Fitt", "Gizelle Gia"),
         "Big Ass Puerto Rican Gizelle Gia Gets Rimmed by Filou Fitt"),
    ],
)
def test_clean_title(title, studio, cast, expected):
    assert clean_title(title, studio, _cast(*cast)) == expected


def test_vplayer_meta_and_hls_duration(monkeypatch):
    import curl_cffi.requests as cf

    hls = "https://s1.example.cfd/abc/play/7p8ao/master.txt"
    master = "#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1,RESOLUTION=960x540\nindex-s540p-v1.txt\n"
    media = "#EXTM3U\n#EXTINF:8.0,\na.woff\n#EXTINF:8.0,\nb.woff\n#EXTINF:4.6,\nc.woff\n#EXT-X-ENDLIST\n"
    calls = []

    def fake_get(url, *, headers, impersonate, timeout, params=None):
        calls.append((url, headers.get("Referer")))
        if url.endswith("/api/stream/tracking"):
            blob = vplayer.encrypt(json.dumps({"stream": {"hls": hls}}), "65s.io")
            return SimpleNamespace(status_code=204, headers={"x-tracking": blob})
        if url.endswith("/api/stream"):
            data = {"data": {"title": "Brazzers - Codi Vore - Two Brats", "poster": "https://65s.io/img/a/b/poster.jpg"}}
            return SimpleNamespace(status_code=200, json=lambda: data)
        return SimpleNamespace(status_code=200, text=master if url == hls else media)

    monkeypatch.setattr(cf, "get", fake_get)
    assert vplayer.meta("https://65s.io/78zcr") == {
        "title": "Brazzers - Codi Vore - Two Brats", "poster": "https://65s.io/img/a/b/poster.jpg",
    }
    assert vplayer.duration_sec("https://65s.io/78zcr") == 21
    assert calls[-1] == ("https://s1.example.cfd/abc/play/7p8ao/index-s540p-v1.txt", "https://65s.io/")

    monkeypatch.setattr(cf, "get", lambda *a, **k: SimpleNamespace(status_code=204, headers={}))
    assert vplayer.duration_sec("https://65s.io/zzzzz") is None


def test_wp_rest_page_with_failed_posts_is_not_catalog_end(monkeypatch):
    from app.connectors.direct_scrapers._browse_base import ListingUnavailable
    from app.connectors.direct_scrapers.xtapes import XtapesScraper

    posts = [{"link": "https://xtapes.la/video/a/"}, {"link": "https://xtapes.la/video/b/"}]
    s = XtapesScraper()
    monkeypatch.setattr(s, "_get", lambda url: SimpleNamespace(status_code=200, text=json.dumps(posts)))

    def boom(p):
        raise RuntimeError("proxy timeout")

    monkeypatch.setattr(s, "_scene", boom)
    with pytest.raises(ListingUnavailable) as e:
        s.crawl_page(3)
    assert not e.value.rejected_only

    ok = SimpleNamespace(title="x")
    monkeypatch.setattr(s, "_scene", lambda p: ok if p["link"].endswith("/a/") else boom(p))
    assert s.crawl_page(3) == [ok]


def test_xtapes_registered_and_first_in_scene_sources():
    from app.api.scenes import _NATIVE_FIRST_ORIGINS
    from app.connectors.direct_scrapers import ALL_BROWSE_SCRAPERS
    from app.connectors.direct_scrapers.xtapes import XtapesScraper
    from app.extractors import _REGISTRY
    from app.extractors.tubes import _embed_iframe

    assert XtapesScraper in ALL_BROWSE_SCRAPERS
    assert _REGISTRY["xtapes"] is _embed_iframe.extract
    assert "tube:xtapes" in _NATIVE_FIRST_ORIGINS
