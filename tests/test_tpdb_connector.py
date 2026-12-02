"""Test TPDB connectora z mockowanym httpx (respx) — paginacja, limit, delta."""
from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from app.connectors.tpdb import TPDBConnector


@pytest.fixture
def fixture_scene() -> dict:
    return json.loads((Path(__file__).parent / "fixtures" / "tpdb_scene.json").read_text())


def _page(scenes: list[dict], current: int, last: int) -> dict:
    return {
        "data": scenes,
        "meta": {"current_page": current, "last_page": last, "per_page": 100, "total": len(scenes) * last},
    }


def test_paginates_and_stops_at_last_page(fixture_scene: dict) -> None:
    page1 = _page([fixture_scene], 1, 2)
    page2_scene = {**fixture_scene, "id": "ddddffff-1111-4111-8111-222222222222", "title": "Two"}
    page2 = _page([page2_scene], 2, 2)

    with respx.mock(base_url="https://api.theporndb.net") as mock:
        route = mock.get("/scenes").mock(
            side_effect=[httpx.Response(200, json=page1), httpx.Response(200, json=page2)]
        )
        c = TPDBConnector(token="t")
        scenes = list(c.fetch_scenes())
        assert [s.title for s in scenes] == ["The Great Heist", "Two"]
        assert route.call_count == 2


def test_respects_limit_and_does_not_fetch_more(fixture_scene: dict) -> None:
    page1 = _page([fixture_scene, {**fixture_scene, "id": "00000000-0000-4000-8000-000000000001", "title": "B"}], 1, 5)
    with respx.mock(base_url="https://api.theporndb.net") as mock:
        route = mock.get("/scenes").mock(return_value=httpx.Response(200, json=page1))
        c = TPDBConnector(token="t")
        scenes = list(c.fetch_scenes(limit=1))
        assert len(scenes) == 1
        # only one page hit because limit reached mid-page
        assert route.call_count == 1


def test_delta_orders_by_created_and_stops_at_since(fixture_scene: dict) -> None:
    """`date=` filtrowal po dacie wydania (na rownosc), delta idzie po dacie dodania."""
    from datetime import UTC, datetime

    new = {**fixture_scene, "created": "2024-06-01T13:00:00.000000Z"}
    old = {
        **fixture_scene,
        "id": "ddddffff-1111-4111-8111-222222222222",
        "title": "Old",
        "created": "2024-06-01T11:00:00.000000Z",
    }
    with respx.mock(base_url="https://api.theporndb.net") as mock:
        route = mock.get("/scenes").mock(
            return_value=httpx.Response(200, json=_page([new, old], 1, 3))
        )
        c = TPDBConnector(token="t")
        scenes = list(c.fetch_scenes(since=datetime(2024, 6, 1, 12, 0, 0, tzinfo=UTC)))
        assert [s.title for s in scenes] == ["The Great Heist"]
        assert route.call_count == 1
        url = str(route.calls[0].request.url)
        assert "orderBy=recently_created" in url
        assert "date=" not in url


def test_released_on_filters_by_release_day(fixture_scene: dict) -> None:
    from datetime import date

    with respx.mock(base_url="https://api.theporndb.net") as mock:
        route = mock.get("/scenes").mock(return_value=httpx.Response(200, json=_page([fixture_scene], 1, 1)))
        c = TPDBConnector(token="t")
        assert len(list(c.fetch_scenes_released_on(date(2026, 9, 15)))) == 1
        params = route.calls[0].request.url.params
        assert params.get("date") == "2026-09-15" and "orderBy" not in params


def test_cache_bust_on_every_listing(fixture_scene: dict) -> None:
    """TPDB keszuje odpowiedzi po adresie: kazda lista dostaje `_`, ten sam na wszystkich stronach."""
    other = {**fixture_scene, "id": "00000000-0000-4000-8000-000000000002", "title": "B"}
    with respx.mock(base_url="https://api.theporndb.net") as mock:
        route = mock.get("/performers/p1/scenes").mock(
            side_effect=[
                httpx.Response(200, json=_page([fixture_scene], 1, 2)),
                httpx.Response(200, json=_page([other], 2, 2)),
            ]
        )
        c = TPDBConnector(token="t")
        assert len(list(c.fetch_scenes_for_performer("p1"))) == 2
        stamps = {r.request.url.params.get("_") for r in route.calls}
        assert len(stamps) == 1 and None not in stamps


def test_token_required(monkeypatch: pytest.MonkeyPatch) -> None:
    # nadpisz wartość z .env (settings cache trzeba wyczyścić)
    from app.config import get_settings
    monkeypatch.setenv("TPDB_API_TOKEN", "")
    get_settings.cache_clear()
    with pytest.raises(RuntimeError, match="TPDB_API_TOKEN"):
        TPDBConnector(token=None)
    get_settings.cache_clear()


def test_handles_empty_data_payload() -> None:
    with respx.mock(base_url="https://api.theporndb.net") as mock:
        mock.get("/scenes").mock(return_value=httpx.Response(200, json={"data": [], "meta": {}}))
        c = TPDBConnector(token="t")
        assert list(c.fetch_scenes()) == []
