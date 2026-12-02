"""Hosterzy bez domeny w DNS (lulu, 21.11.2026): app/scheduler/hoster_dns.py."""
from __future__ import annotations

import socket

import pytest
from sqlalchemy import text

from app.scheduler import hoster_dns as hd


def _raise(errno):
    def f(*a, **k):
        raise socket.gaierror(errno, "x")

    return f


@pytest.mark.parametrize(
    "errno, want",
    [(socket.EAI_NONAME, False), (getattr(socket, "EAI_NODATA", socket.EAI_NONAME), False), (socket.EAI_AGAIN, None)],
)
def test_resolve_classification(monkeypatch, errno, want):
    monkeypatch.setattr(hd.socket, "getaddrinfo", _raise(errno))
    assert hd.resolves("luluvido.com") is want


def test_dead_needs_every_try(monkeypatch):
    answers = iter([False, True, False])
    monkeypatch.setattr(hd, "resolves", lambda h: next(answers))
    assert hd.is_dead("x.com", pause=0) is False
    monkeypatch.setattr(hd, "resolves", lambda h: False)
    assert hd.is_dead("x.com", pause=0) is True
    # Chwilowy blad resolvera (None) to nie martwa domena.
    monkeypatch.setattr(hd, "resolves", lambda h: None)
    assert hd.is_dead("x.com", pause=0) is False


def test_resolver_outage_changes_nothing(monkeypatch):
    monkeypatch.setattr(hd, "resolves", lambda h: None)

    def boom(*a, **k):
        raise AssertionError("baza nie powinna byc ruszana")

    monkeypatch.setattr(hd, "session_scope", boom)
    assert hd.run_hoster_dns_watch()["skipped"] == "resolver"


def test_host_sql_escapes_colon_for_text():
    # "(?:www" bez "\:" text() wzialby za parametr :www.
    sql = text(f"SELECT {hd._HOST_SQL} FROM movie_playback_sources WHERE x = :h")
    assert set(sql.compile().params) == {"h"}
    assert "(?:www" in str(sql.compile())
