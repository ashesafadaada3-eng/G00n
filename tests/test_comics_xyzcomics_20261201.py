"""xyzcomics.com: artysta z tytulu, serie z czesci, daty ponownych wpisow (1.12.2026)."""
from __future__ import annotations

from datetime import date

import pytest

from app.comics import xyzcomics as xyz
from app.comics.resolver import depicts_minors, same_artist


@pytest.fixture(autouse=True)
def _no_db_artists(monkeypatch):
    monkeypatch.setattr(xyz, "db_artist_keys", lambda: frozenset())


@pytest.mark.parametrize(("title", "known", "given", "artists", "rest"), [
    ("JDseal \u2013 Serum 42XXL Chapter 1", {"jdseal"}, ["JDseal"], ["JDseal"], "Serum 42XXL Chapter 1"),
    ("Taziota \u2013 One Night Stand", {"taziota"}, [], ["Taziota"], "One Night Stand"),
    ("[Mikehh] White Bride of the Black Midget", set(), [], ["Mikehh"], "White Bride of the Black Midget"),
    ("Wonder Woman [Tom Reynolds]", set(), [], ["Tom Reynolds"], "Wonder Woman"),
    ("Penny Gadget [TEKU] (Inspector Gadget)", set(), [], ["TEKU"], "Penny Gadget (Inspector Gadget)"),
    ("Horsepower by Piltikitron", set(), [], ["Piltikitron"], "Horsepower"),
    ("Daughter is waiting for daddy (by ROSSNutkinChan)", set(), [], ["ROSSNutkinChan"], "Daughter is waiting for daddy"),
    ("10 AM by LoseKorntrol, Hijab 3DX", set(), [], ["LoseKorntrol"], "10 AM"),
    ("CrazyDad3D \u2013 Family Sins 27", {"crazydad3d"}, [], ["CrazyDad3D"], "Family Sins 27"),
    ("Seiren- Some Little Sins", {"seiren"}, [], ["Seiren"], "Some Little Sins"),
    ("ZZZ- Grow In Snow 1 CE", {"zzzcomic"}, [], ["ZZZ"], "Grow In Snow 1 CE"),
    ("The Hornblower- Tracy Scops", {"tracyscops"}, [], ["Tracy Scops"], "The Hornblower"),
    # segment, ktory nie jest tagiem, zostaje w tytule
    ("Mount Olympus- Valkyrie", {"adventures"}, [], [], "Mount Olympus- Valkyrie"),
    # artysta juz jest: "Sunstone" (tez tag) to tytul serii, nie drugi artysta
    ("[Shiniez] Sunstone \u2013 Volume 8", {"sunstone", "shiniez"}, [], ["Shiniez"], "Sunstone \u2013 Volume 8"),
    ("CrazyDad3D \u2013 Family Sins 27 (Spanish)", {"crazydad3d"}, [], ["CrazyDad3D"], "Family Sins 27"),
])
def test_split_artist(title, known, given, artists, rest):
    assert xyz.split_artist(title, known, given) == (artists, rest)


def test_artist_from_tag_known_elsewhere(monkeypatch):
    monkeypatch.setattr(xyz, "db_artist_keys", lambda: frozenset({"tracyscops"}))
    part = xyz.to_part(_post(1, "Spidercest- Ultimate Spider-Man XXX 13", tags=[("R-ex", 8), ("Tracyscops", 9)]))
    assert part.artists == ["Tracyscops"] and part.base == "Spidercest- Ultimate Spider-Man XXX"


def test_split_artist_known_from_other_sites():
    names = frozenset({"hermitmoth", "tsfsingularity", "cuncyun", "art"})
    assert xyz.split_artist("Hermit Moth \u2013 College Drama", set(), [], names) == (["Hermit Moth"], "College Drama")
    assert xyz.split_artist("TSFSingularity \u2013 CunCyun \u2013 Deus Ex Makima (Chainsaw Man)", set(), [], names) == (
        ["TSFSingularity", "CunCyun"], "Deus Ex Makima (Chainsaw Man)")
    # krotka nazwa z bazy nie wystarcza
    assert xyz.split_artist("Art \u2013 Class", set(), [], names) == ([], "Art \u2013 Class")


@pytest.mark.parametrize(("title", "base", "number"), [
    ("Family Sins 27", "Family Sins", 27),
    ("Serum 42XXL Chapter 1", "Serum 42XXL", 1),
    ("Tits in the Wringer Part 7", "Tits in the Wringer", 7),
    ("Sunstone \u2013 Volume 8", "Sunstone", 8),
    ("Divine Intervention #2", "Divine Intervention", 2),
    ("One Night Stand", "One Night Stand", None),
    ("10 AM", "10 AM", None),
])
def test_series_part(title, base, number):
    assert xyz.series_part(title) == (base, number)


def _post(pid: int, title: str, *, pages=2, tags=(), cats=("Porn Comics",), posted="2026-11-29", folder="2026/11"):
    return xyz.Post(
        id=pid, url=f"{xyz.BASE}/p{pid}/", title=title, posted_at=date.fromisoformat(posted),
        categories=list(cats), tags=list(tags),
        pages=[f"{xyz.BASE}/wp-content/uploads/{folder}/p{pid}-{i}.webp" for i in range(pages)],
        thumb=f"{xyz.BASE}/wp-content/uploads/{folder}/p{pid}-0-240x360.webp",
    )


def test_group_and_build_series():
    tags = [("CrazyDad3D", 700), ("Incest", 4272), ("Milf", 7772), ("rare typo", 1)]
    posts = [
        _post(3, "CrazyDad3D \u2013 Family Sins 3", tags=tags, cats=("3D Comics",)),
        _post(1, "CrazyDad3D \u2013 Family Sins 1", tags=tags, cats=("3D Comics",), posted="2026-11-30", folder="2019/02"),
        _post(2, "Family Sins 2 [CrazyDad3D]", tags=tags, cats=("3D Comics",)),
        _post(4, "[CrazyDad3D] Family Sins 2", tags=tags, cats=("3D Comics",), pages=5),  # ta sama czesc, wiecej stron
        _post(5, "CrazyDad3D \u2013 Family Sins 2 (Spanish)", tags=tags),
        _post(6, "Taziota \u2013 One Night Stand", tags=[("Taziota", 51)], cats=("3D Comics",)),
        _post(7, "[Shiniez] Hentai thing", cats=("Hentai Comics",)),
    ]
    groups = xyz.group_posts(posts)
    comics = sorted((xyz.build_comic(g) for g in groups), key=lambda c: c.title)
    assert [c.title for c in comics] == ["Family Sins", "One Night Stand"]
    fam = comics[0]
    assert fam.artists == ["CrazyDad3D"] and fam.kind == "3D"
    assert [c.url for c in fam.chapters] == [f"{xyz.BASE}/p1/", f"{xyz.BASE}/p4/", f"{xyz.BASE}/p3/"]
    assert fam.url == f"{xyz.BASE}/p1/" and fam.cover_url.endswith("p1-0-240x360.webp")
    # tag artysty nie jest tagiem, rzadki tag tylko do blokady
    assert fam.tags == ["Incest", "Milf"] and "rare typo" in fam.check_only_tags
    # pojedyncza czesc z numerem szuka dubla tez po tytule serii
    one = xyz.build_comic([xyz.to_part(_post(9, "NerdHolic 7 [Hachijuu]"))])
    assert one.title == "NerdHolic 7" and one.alt_title == "NerdHolic"
    assert one.chapters[0].title == "NerdHolic 7 [Hachijuu]"
    # stary komiks z nowa data: liczy sie miesiac wgrania obrazkow
    assert fam.chapters[0].released_at == date(2019, 2, 1)
    assert fam.chapters[2].released_at == date(2026, 11, 29)


def test_content_images_full_size_in_order():
    html = (
        '<img width="240" height="360" src="https://xyzcomics.com/wp-content/uploads/2020/07/Serum-0006-240x360.webp" '
        'srcset="https://xyzcomics.com/wp-content/uploads/2020/07/Serum-0006-480x720.webp 480w">'
        '<img src="https://xyzcomics.com/wp-content/uploads/2020/07/Serum-0007-240x360.webp">'
        '<img src="https://xyzcomics.com/wp-content/uploads/2020/07/Serum-0006-360x540.webp">'
        '<img src="https://xyzcomics.com/wp-content/themes/x/logo.png">'
    )
    images = xyz.content_images(html)
    assert images[0].endswith("Serum-0006-240x360.webp") and len(images) == 3
    assert list(dict.fromkeys(xyz._SIZE_RE.sub("", s) for s in images)) == [
        "https://xyzcomics.com/wp-content/uploads/2020/07/Serum-0006.webp",
        "https://xyzcomics.com/wp-content/uploads/2020/07/Serum-0007.webp",
    ]


def test_minor_tags_block():
    pc = xyz.build_comic([xyz.to_part(_post(1, "A \u2013 B", tags=[("A", 30), ("young girl", 86)]))])
    assert depicts_minors(pc)
    pc = xyz.build_comic([xyz.to_part(_post(1, "A \u2013 B", tags=[("A", 30), ("teen", 223)]))])
    assert not depicts_minors(pc)


def test_same_artist_spacing_and_suffix():
    assert same_artist({"amano44"}, {"amano44"})
    assert same_artist({"johnpersons"}, {"johnpersonscom"})
    assert not same_artist({"jmoz"}, {"jmozcomix"})  # za krotki na dopisek
    assert not same_artist({"kinkymation"}, {"deathpulse"})
