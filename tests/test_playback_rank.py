"""Kolejnosc zrodel od najszybszego dla urzadzenia (prosba Jana 16.11.2026)."""
from __future__ import annotations

from app import playback_rank as pr
from app.playback_rank import Ranker, Stat

# Liczby z prodzie, 7 dni do 16.11.2026 (p50 ttff, bez czasu od tapniecia).
_GLOBAL = {
    "freeomovie:voe": Stat(attempts=393, successes=363, timed=363, median_s=2.4),
    "pandamovies:mixdrop": Stat(attempts=723, successes=621, timed=621, median_s=4.0),
    "pandamovies:playmogo": Stat(attempts=395, successes=289, timed=289, median_s=4.1),
    "pandamovies:luluvido": Stat(attempts=375, successes=62, timed=62, median_s=2.8),
}


def _order(r: Ranker, origins: list[str]) -> list[str]:
    return sorted(origins, key=r.cost)


def test_reliable_beats_fast_but_failing():
    # luluvido startuje szybciej niz mixdrop, ale gra w 16%: musi stac za nim.
    r = Ranker(_GLOBAL, {})
    assert _order(r, list(_GLOBAL)) == [
        "freeomovie:voe", "pandamovies:mixdrop", "pandamovies:playmogo", "pandamovies:luluvido",
    ]


def test_device_history_moves_order_gradually():
    # Ten telefon: voe nie gra (blokada operatora). Jedna porazka jeszcze nie przestawia,
    # kilka juz tak.
    one = Ranker(_GLOBAL, {"freeomovie:voe": Stat(1, 0, 0, None)})
    assert _order(one, ["freeomovie:voe", "pandamovies:mixdrop"])[0] == "freeomovie:voe"
    many = Ranker(_GLOBAL, {"freeomovie:voe": Stat(6, 0, 0, None)})
    assert _order(many, ["freeomovie:voe", "pandamovies:mixdrop"])[0] == "pandamovies:mixdrop"


def test_device_speed_counts():
    # Na tym telefonie mixdrop rusza w 1 s (blisko CDN), voe w 9 s.
    own = {
        "freeomovie:voe": Stat(8, 8, 8, 9.0),
        "pandamovies:mixdrop": Stat(8, 8, 8, 1.0),
    }
    r = Ranker(_GLOBAL, own)
    assert _order(r, ["freeomovie:voe", "pandamovies:mixdrop"]) == ["pandamovies:mixdrop", "freeomovie:voe"]


def test_unknown_origin_goes_behind_proven_but_before_broken():
    r = Ranker(_GLOBAL, {})
    order = _order(r, ["new:hoster", "freeomovie:voe", "pandamovies:luluvido"])
    assert order == ["freeomovie:voe", "new:hoster", "pandamovies:luluvido"]


def test_empty_stats_are_neutral():
    r = Ranker({}, {})
    assert r.cost("a") == r.cost("b") == r.cost(None)


def test_ranker_for_survives_db_error():
    class Broken:
        def begin_nested(self):
            raise RuntimeError("db down")

    r = pr.ranker_for(Broken(), "dev")
    assert r.global_stats == {} and r.device_stats == {}


def test_shared_legacy_device_has_no_own_stats(monkeypatch):
    calls = []

    class Session:
        def begin_nested(self):
            class Ctx:
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            return Ctx()

    monkeypatch.setattr(pr, "_global_stats", lambda s: _GLOBAL)
    monkeypatch.setattr(pr, "_load", lambda s, days, device_id=None: calls.append(device_id) or {})
    pr.ranker_for(Session(), "legacy-shared")
    pr.ranker_for(Session(), "abc")
    assert calls == ["abc"]


def test_movie_sort_keeps_dead_family_last():
    from app.api.movies import _movie_sort_key

    r = Ranker(_GLOBAL, {})
    origins = ["mangoporn:seekplayer", "pandamovies:playmogo", "freeomovie:voe", "pandamovies:luluvido"]
    got = sorted(origins, key=lambda o: _movie_sort_key(o, r))
    assert got == ["freeomovie:voe", "pandamovies:playmogo", "pandamovies:luluvido", "mangoporn:seekplayer"]
