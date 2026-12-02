"""Martwe miniatury (zgloszenie 9a5d2416, 20.11.2026)."""
from __future__ import annotations

from app import dead_thumbs as dt


def test_remember_only_gone_statuses(monkeypatch):
    stored = []
    monkeypatch.setattr(dt, "_store", lambda h, u, s: stored.append((u, s)))

    class SyncThread:
        def __init__(self, target, args, daemon):
            self.target, self.args = target, args

        def start(self):
            self.target(*self.args)

    monkeypatch.setattr(dt.threading, "Thread", SyncThread)
    dt._seen.clear()
    for status in (403, 429, 500, 502):
        dt.remember("https://cdn.example/a.jpg", status)  # blokada albo chwilowy blad
    assert stored == []
    dt.remember("https://cdn.example/a.jpg", 404)
    dt.remember("https://cdn.example/a.jpg", 404)  # drugi raz bez zapisu
    dt.remember("https://cdn.example/b.jpg", 410)
    assert stored == [("https://cdn.example/a.jpg", 404), ("https://cdn.example/b.jpg", 410)]


def test_dead_among_maps_hashes_back(monkeypatch):
    urls = ["https://cdn.example/a.jpg", "https://cdn.example/b.jpg", None]

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def scalars(self):
            return iter(self.rows)

    class Ctx:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Session:
        def begin_nested(self):
            return Ctx()

        def execute(self, stmt, params):
            assert len(params["h"]) == 2
            return Result([dt._hash("https://cdn.example/b.jpg")])

    assert dt.dead_among(Session(), urls) == {"https://cdn.example/b.jpg"}
    assert dt.dead_among(Session(), [None, ""]) == set()

    class Broken:
        def begin_nested(self):
            raise RuntimeError("db")

    assert dt.dead_among(Broken(), urls) == set()  # lista ma sie wyswietlic mimo bledu
