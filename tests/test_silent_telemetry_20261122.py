"""Telemetria cichych awarii (22.11.2026): status 'abandoned' i raport tygodniowy po drogach."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.api.playback_events import PlaybackEventIn


def _report_module():
    path = Path(__file__).resolve().parents[1] / "scripts" / "hoster_weekly_report.py"
    spec = importlib.util.spec_from_file_location("hoster_weekly_report", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_abandoned_status_accepted():
    ev = PlaybackEventIn(origin="tube:sxyprncom", status="abandoned", error_kind="loading", total_ms=12000)
    assert ev.status == "abandoned"
    with pytest.raises(ValidationError):
        PlaybackEventIn(origin="tube:sxyprncom", status="gave_up")


def test_rank_and_watchdogs_skip_abandoned():
    from app import playback_rank
    from app.scheduler import quality_watchdog, source_stats

    assert "status <> 'abandoned'" in playback_rank._STATS_SQL
    src = Path(quality_watchdog.__file__).read_text(encoding="utf-8")
    assert src.count("status <> 'abandoned'") >= 2
    assert "coalesce(error_kind, '') = ANY(:new_kinds)" in src
    assert "status <> 'abandoned'" in Path(source_stats.__file__).read_text(encoding="utf-8")


class _FakeSession:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, *_a, **_k):
        return self.rows


def _via(origin, via, n0, n1, ok0, ok1, p0, p1):
    return SimpleNamespace(origin=origin, via=via, n0=n0, n1=n1, ok0=ok0, ok1=ok1, p0=p0, p1=p1)


def test_route_shift_and_slowdown_flagged():
    mod = _report_module()
    rows = [
        # sxyprn-like: proxy-re grows from 0 to a third of plays
        _via("tube:sxyprncom", "phone", 200, 300, 200, 300, 3000, 3000),
        _via("tube:sxyprncom", "proxy-re", 100, 0, 100, 0, 6800, None),
        # same speed, same share: no line
        _via("tube:xvideoscom", "backend", 500, 500, 490, 490, 1500, 1450),
        # slowdown on one route
        _via("tube:fpoxxx", "phone", 40, 40, 40, 40, 10800, 5700),
    ]
    lines = mod._speed_and_route_lines(_FakeSession(rows), ["x"])
    text = "\n".join(lines)
    assert "tube:sxyprncom" in text and "proxy-re udzial 0% -> 33%" in text
    assert "tube:fpoxxx: phone wolniej 5.7 -> 10.8 s" in text
    assert "xvideos" not in text


def test_slowdown_against_slower_of_two_previous_weeks():
    mod = _report_module()
    noisy = _via("tube:porntrexcom", "proxy", 100, 100, 57, 56, 5900, 3100)
    noisy.p2 = 5300  # dwa tygodnie temu tez bylo wolno: szum, nie zwolnienie
    real = _via("tube:fpoxxx", "phone", 40, 60, 40, 60, 10800, 5700)
    real.p2 = 6800
    text = "\n".join(mod._speed_and_route_lines(_FakeSession([noisy, real]), ["x"]))
    assert "porntrex" not in text
    assert "tube:fpoxxx: phone wolniej 5.7 -> 10.8 s" in text


def test_small_noise_not_flagged():
    mod = _report_module()
    rows = [_via("tube:a", "backend", 30, 30, 15, 15, 9000, 3000)]  # za malo udanych
    assert mod._speed_and_route_lines(_FakeSession(rows), ["x"]) == []
