"""paradisehill_cdn chowa i oddaje zrodla per host serwera wideo (przeglad kodu 2.11.2026)."""
from __future__ import annotations

import pytest

from app.connectors import paradisehill
from app.scheduler import paradisehill_cdn as cdn

R = cdn.REASON


def _page(name: str) -> str:
    return f"https://paradisehill.cc/{name}/"


@pytest.fixture
def world(monkeypatch):
    """hosts: strona -> host czesci (None = brak videoList); up: hosty, ktore odpowiadaja."""
    state = {
        "hosts": {}, "up": set(), "live": [], "hidden": {}, "rows": [], "marked": {}, "revived": [],
    }

    def parts(page):
        host = state["hosts"].get(page)
        return [(f"https://{host}/video/x_part1.mp4", "Part 1")] if host else []

    monkeypatch.setattr(cdn, "_HOSTS", {})
    monkeypatch.setattr(paradisehill, "fetch_and_extract_parts", parts)
    monkeypatch.setattr(cdn, "_part_plays", lambda url, ref: url.split("/")[2] in state["up"])
    monkeypatch.setattr(cdn, "_samples", lambda: (state["live"], state["hidden"]))
    monkeypatch.setattr(cdn, "_live_rows", lambda: state["rows"])

    def mark(ids, host):
        state["marked"][host] = list(ids)
        return len(ids)

    monkeypatch.setattr(cdn, "_mark", mark)
    monkeypatch.setattr(cdn, "_revive", lambda reason: state["revived"].append(reason) or 7)
    return state


def test_verdict():
    assert cdn.verdict([False, False]) is False
    assert cdn.verdict([True, True, True]) is True
    assert cdn.verdict([True, False]) is None
    assert cdn.verdict([False]) is None


def test_hides_only_sources_on_down_host(world):
    world["hosts"] = {_page(p): h for p, h in {
        "a1": "v1.example", "a2": "v1.example", "a3": "v1.example",
        "b1": "v2.example", "b2": "v2.example",
    }.items()}
    world["up"] = {"v2.example"}
    world["live"] = [_page(p) for p in ("a1", "b1", "a2", "b2")]
    # a3 nie bylo w probce: host z jego strony; c1 bez videoList zostaje.
    world["rows"] = [(p, _page(p)) for p in ("a1", "a2", "a3", "b1", "b2", "c1")]
    out = cdn.run_paradisehill_cdn_watch()
    assert out["down"] == ["v1.example"]
    assert world["marked"] == {"v1.example": ["a1", "a2", "a3"]}
    assert world["revived"] == []


def test_mixed_result_on_host_changes_nothing(world, monkeypatch):
    world["hosts"] = {_page("a1"): "v1.example", _page("a2"): "v1.example"}
    world["live"] = [_page("a1"), _page("a2")]
    calls = iter([True, False])
    monkeypatch.setattr(cdn, "_part_plays", lambda url, ref: next(calls))
    out = cdn.run_paradisehill_cdn_watch()
    assert out["down"] == [] and world["marked"] == {} and world["revived"] == []


def test_revives_only_group_that_plays_again(world):
    world["hosts"] = {_page(p): h for p, h in {
        "a1": "v1.example", "a2": "v1.example",
        "c1": "v3.example", "c2": "v3.example", "c3": "v3.example",
    }.items()}
    world["up"] = {"v1.example"}
    world["hidden"] = {
        f"{R}:v1.example": [_page("a1"), _page("a2")],
        f"{R}:v3.example": [_page("c1"), _page("c2")],
    }
    # c3 to nowy film z padnietego hosta, dalej zywy: chowamy go po werdykcie z grupy v3.
    world["rows"] = [("c3", _page("c3"))]
    out = cdn.run_paradisehill_cdn_watch()
    assert world["revived"] == [f"{R}:v1.example"]
    assert world["marked"] == {"v3.example": ["c3"]}
    assert out["down"] == ["v3.example"]


def test_legacy_reason_without_host_is_revived_when_its_films_play(world):
    world["hosts"] = {_page("a1"): "v1.example", _page("a2"): "v1.example"}
    world["up"] = {"v1.example"}
    world["hidden"] = {R: [_page("a1"), _page("a2")]}
    cdn.run_paradisehill_cdn_watch()
    assert world["revived"] == [R]


def test_cached_host_skips_page_fetch(world):
    world["hosts"] = {_page("a1"): "v1.example", _page("a2"): "v1.example"}
    world["live"] = [_page("a1"), _page("a2")]
    world["rows"] = [("a9", _page("a9"))]
    cdn._HOSTS[_page("a9")] = ("v1.example", cdn.time.monotonic())
    cdn.run_paradisehill_cdn_watch()
    assert world["marked"] == {"v1.example": ["a9"]}
