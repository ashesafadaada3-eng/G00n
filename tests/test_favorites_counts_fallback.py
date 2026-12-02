"""Liczniki "+N" nie wywracaja listy ulubionych (GOON-D6, 24.11.2026)."""
from __future__ import annotations

import threading
import time
import uuid

import pytest

from app.api import favorites as fav


@pytest.fixture(autouse=True)
def _clean_cache():
    for d in (fav._counts_cache, fav._counts_seen, fav._counts_locks):
        d.clear()
    yield
    for d in (fav._counts_cache, fav._counts_seen, fav._counts_locks):
        d.clear()


def _background_calls(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(fav, "_refresh_in_background", lambda key: calls.append(key))
    return calls


def test_timeout_without_cache_gives_empty_counts_and_retries_in_background(monkeypatch):
    seen_timeout = []

    def boom(key, *, timeout_ms=None):
        seen_timeout.append(timeout_ms)
        raise RuntimeError("canceling statement due to statement timeout")

    monkeypatch.setattr(fav, "_compute_counts", boom)
    background = _background_calls(monkeypatch)
    assert fav._cached_new_counts("d", kind="performer") == {}
    assert seen_timeout == [fav._COUNTS_SYNC_TIMEOUT_MS]
    assert background == [("d", "performer")]


def test_timeout_with_old_cache_gives_old_counts(monkeypatch):
    gid = uuid.uuid4()
    # Starszy niz _COUNTS_MAX_AGE_SEC: normalnie liczony na miejscu, po bledzie i tak lepszy niz nic.
    fav._counts_cache[("d", "studio")] = (time.monotonic() - fav._COUNTS_MAX_AGE_SEC - 1, {gid: (3, 1)})

    def boom(key, *, timeout_ms=None):
        raise RuntimeError("timeout")

    monkeypatch.setattr(fav, "_compute_counts", boom)
    _background_calls(monkeypatch)
    assert fav._cached_new_counts("d", kind="studio") == {gid: (3, 1)}


def test_busy_lock_does_not_wait_past_budget(monkeypatch):
    monkeypatch.setattr(fav, "_COUNTS_WAIT_SEC", 0.05)
    monkeypatch.setattr(fav, "_compute_counts", lambda key, *, timeout_ms=None: pytest.fail("liczy drugi raz"))
    lock = fav._counts_lock(("d", "performer"))
    lock.acquire()
    try:
        assert fav._cached_new_counts("d", kind="performer") == {}
    finally:
        lock.release()


def test_background_failure_keeps_old_counts_as_fresh(monkeypatch):
    gid = uuid.uuid4()
    key = ("d", "performer")
    fav._counts_cache[key] = (time.monotonic() - fav._COUNTS_FRESH_SEC - 1, {gid: (2, 0)})

    def boom(key, *, timeout_ms=None):
        raise RuntimeError("timeout")

    monkeypatch.setattr(fav, "_compute_counts", boom)
    done = threading.Event()
    real_thread = threading.Thread

    class _Thread(real_thread):
        def run(self):
            try:
                super().run()
            finally:
                done.set()

    monkeypatch.setattr(fav.threading, "Thread", _Thread)
    fav._refresh_in_background(key)
    assert done.wait(5)
    at, counts = fav._counts_cache[key]
    assert counts == {gid: (2, 0)}
    # Kolejna proba dopiero po _COUNTS_FRESH_SEC, nie przy kazdym wejsciu na liste.
    assert time.monotonic() - at < fav._COUNTS_FRESH_SEC
    assert not fav._counts_lock(key).locked()


def test_success_path_unchanged(monkeypatch):
    gid = uuid.uuid4()

    def ok(key, *, timeout_ms=None):
        fav._store_counts(key, time.monotonic(), {gid: (1, 0)})

    monkeypatch.setattr(fav, "_compute_counts", ok)
    background = _background_calls(monkeypatch)
    assert fav._cached_new_counts("d", kind="performer") == {gid: (1, 0)}
    assert background == []
