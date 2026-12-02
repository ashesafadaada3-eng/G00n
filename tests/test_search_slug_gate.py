from app.connectors.direct_scrapers._search_base import BaseSearchScraper

gate = BaseSearchScraper._slug_matches_query


def test_short_only_names_never_match():
    # Kiedys True dla kazdego slugu: "Wa A" trafial do 498 scen, "Al B" do 485.
    for name in ("Wa A", "Al B", "T P", "Ms P", "L A S", "Cl O"):
        assert not gate("tidy-up", name)
        assert not gate("wa-a-hot-scene", name)


def test_phrase_gate_unchanged_for_normal_names():
    assert gate("tiffani-time-first-scene", "Tiffani Time")
    assert not gate("first-time-with-tiffani", "Tiffani Time")
    assert gate("violet_myers_prodigious", "Violet Myers")
    # czlon < 3 znakow pomijany, reszta frazy dalej musi pasowac
    assert gate("mia-li-in-the-shower", "Mia Li")


def test_short_token_must_stay_in_phrase():
    # Zgloszenie a6bc7e09 (2026-11-09): pominiety krotki czlon zostawial samo "bangs"/"sara".
    slug = "sarah-arabic-stunning-milf-bangs-her-sons-tutor"
    for name in ("MJ Bangs", "Pf Bangs", "Sara V", "Sarah Z"):
        assert not gate(slug, name)
    assert gate("sara-v-gets-wet", "Sara V")
    assert not gate("sara-vixen-gets-wet", "Sara V")
    assert gate("mj-bangs-pov", "MJ Bangs")
