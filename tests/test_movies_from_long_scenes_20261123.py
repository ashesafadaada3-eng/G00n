"""Pelne filmy z tubow do zakladki Filmy (23.11.2026): reguly dopasowania i odtwarzanie."""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import uuid
from types import SimpleNamespace

import pytest

_spec = importlib.util.spec_from_file_location(
    "movies_from_long_scenes",
    pathlib.Path(__file__).resolve().parents[1] / "scripts" / "movies_from_long_scenes.py",
)
mfs = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = mfs  # dataclass szuka modulu po nazwie
_spec.loader.exec_module(mfs)


def _cand(title, dur_min=None, year=None, cast=(), dur_sec=None):
    return {
        "id": uuid.uuid4().hex, "title": title,
        "duration": dur_sec if dur_sec is not None else (dur_min * 60 if dur_min else None),
        "date": f"{year}-01-01" if year else None,
        "performers": [{"name": n} for n in cast],
    }


def _decide(title, scene_min, cands, perfs=(), scene_sec=None):
    scene = mfs.Scene(uuid.uuid4(), title, scene_sec or scene_min * 60, set(perfs))
    vs, year = mfs.variants(title)
    best = ("none", None, "")
    for v in vs:
        res = mfs._decide(scene, v, year, cands)
        if res[0] == "confident":
            return res
        if res[0] == "ambiguous":
            best = res
    return best


def test_variants_strip_noise_and_keep_year():
    vs, year = mfs.variants("Pink Parade (1990) Full Movie")
    assert vs[0].q == "Pink Parade" and year == 1990
    vs, year = mfs.variants("night trips 2 full adult movie andrew blake 1990")
    assert any(v.q == "night trips 2" for v in vs) and year == 1990
    vs, _ = mfs.variants("Fur.Trade.XXX.720p.WEBRip.MP4-VSEX")
    assert vs[0].q.lower().startswith("fur trade")
    vs, _ = mfs.variants("Busty Blonde Takes Double Anal, Piss Showers and Gets Fucked Hard By Two")
    assert vs == []  # opis sceny, nie tytul filmu: bez zapytan do TPDB


def test_dry_run_errors_are_rejected():
    # "Italian Classic" -> "Classic" (Ribu Video, 90 min, scena 86 min)
    assert _decide("Italian Classic", 86, [_cand("Classic", 90, 2010)])[0] == "none"
    # pierwsza czesc przed " - " bez obsady
    assert _decide("Schulmadchen - Goren ficken", 78, [_cand("Schulmadchen", 86, 1986)])[0] == "none"
    assert _decide("Casting Couch-HD - Ava's Interracial Escapade", 73,
                   [_cand("Casting Couch", 75, 2015)])[0] == "none"


def test_dry_run_hits_are_kept():
    assert _decide("Love Hotel", 71, [_cand("Love Hotel", 71, 1990)])[0] == "confident"
    res = _decide("Twins - lesbian - Bobbi Starr - Ariel X", 177,
                  [_cand("Twins", 177, 2012, ["Bobbi Starr", "Ariel X"]), _cand("Twins", 95, 1999)],
                  perfs={"bobbi starr", "ariel x"})
    assert res[0] == "confident" and res[1]["duration"] == 177 * 60
    res = _decide("Big Titty Mamas 2 (Full Movie)", 97,
                  [_cand("Big Titty Mamas 2", 93, 2024, ["Ava Addams"])], perfs={"ava addams"})
    assert res[0] == "confident"
    # inny numer serii to inny film
    assert _decide("4 On 1 Gang Bangs #12", 106, [_cand("4 on 1 Gang Bangs 11", 106)])[0] == "none"


def test_same_length_twins_stay_ambiguous_but_length_breaks_ties():
    two = [_cand("Shattered", dur_sec=4200), _cand("Shattered", dur_sec=4210)]
    assert _decide("Shattered", 70, two)[0] == "ambiguous"
    one = [_cand("Lost Love", 155, 2019), _cand("Lost Love", 88, 2019)]
    assert _decide("Lost Love (2019)", 155, one)[0] == "confident"


def test_movie_resolve_uses_tube_extractor(monkeypatch):
    from app.api import playback
    from app.extractors._models import StreamSource

    movie_id, pb_id = uuid.uuid4(), uuid.uuid4()
    pb = SimpleNamespace(
        id=pb_id, movie_id=movie_id, origin="tube:porntrexcom",
        page_url="https://www.porntrex.com/video/1/x/", embed_url=None, stream_url=None,
        quality=None, duration_sec=6000, thumbnail_url=None, animated_thumbnail_url=None,
        dead_at=None, dead_reason=None,
    )
    session = SimpleNamespace(get=lambda _cls, _id: pb, commit=lambda: None, rollback=lambda: None)
    asked = []

    def fake_extract(sitetag, page_url, **_kw):
        asked.append((sitetag, page_url))
        return [StreamSource(link="https://cdn.example/v.mp4", quality="720p", type="mp4")]

    monkeypatch.setattr(playback, "try_extract", fake_extract)
    out = playback.resolve_movie_playback(
        movie_id, pb_id, session, device_id="d", body=None,
        x_goon_page_html=None, x_goon_hosters=None,
    )
    assert asked == [("porntrexcom", pb.page_url)]
    assert out.links and out.links[0].stream_url.startswith("/proxy/")


def test_movie_tube_source_dead_check_uses_tube_extractor(monkeypatch):
    from app.api import playback
    from app.extractors import HosterDead

    pb = SimpleNamespace(origin="tube:porntrexcom", page_url="https://www.porntrex.com/video/2/y/",
                         embed_url=None)

    def gone(*_a, **_k):
        raise HosterDead("video deleted")

    monkeypatch.setattr(playback, "try_extract", gone)
    assert playback._movie_source_confirmed_dead(pb) is True


@pytest.mark.parametrize("origin,want", [("tube:porntrexcom", "porntrex")])
def test_label_rule_matches_app(origin, want):
    # Ta sama regula co sourceLabel w mobile/src/screens/MovieDetailScreen.tsx
    import re

    assert re.sub(r"(com|org|net|xxx|ph|to|tv|cc)$", "", origin[5:], flags=re.I) == want
