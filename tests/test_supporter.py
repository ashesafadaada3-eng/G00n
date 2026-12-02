"""Wspierajacy: kody, okresy, plany z ustawien i podpis powiadomien operatora platnosci.

Testy bez bazy: logika czasu i kodow jest czysta, a sciezki SQL (kod jednorazowy, limit
urzadzen, platnosc zaliczana raz) sprawdza scripts/supporter_selftest.py na zywej bazie.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.config import get_settings
from app.supporter import nowpayments, service

NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _clean_settings(monkeypatch: pytest.MonkeyPatch):
    for name in ("SUPPORTER_YEAR_USD", "SUPPORTER_YEAR_PLUS_USD", "SUPPORTER_LIFETIME_USD"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_code_normalize_and_format() -> None:
    assert service.normalize_code(" abcd-efgh jkmn ") == "ABCDEFGHJKMN"
    assert service.normalize_code(None) == ""
    assert service.format_code("ABCDEFGHJKMN") == "ABCD-EFGH-JKMN"


def test_new_code_uses_unambiguous_alphabet() -> None:
    codes = {service.new_code() for _ in range(200)}
    assert len(codes) == 200
    for c in codes:
        assert len(c) == service.CODE_LEN
        assert set(c) <= set(service.CODE_ALPHABET)
        assert not set(c) & set("ILOU01")
        assert service.normalize_code(service.format_code(c)) == c


def test_extend_until_adds_to_running_period() -> None:
    running = NOW + timedelta(days=100)
    assert service.extend_until(running, 365, NOW) == running + timedelta(days=365)


def test_extend_until_restarts_after_expiry() -> None:
    expired = NOW - timedelta(days=40)
    assert service.extend_until(expired, 30, NOW) == NOW + timedelta(days=30)
    assert service.extend_until(None, 30, NOW) == NOW + timedelta(days=30)


def test_is_active() -> None:
    assert service.is_active(True, None, NOW)
    assert service.is_active(False, NOW + timedelta(seconds=1), NOW)
    assert not service.is_active(False, NOW, NOW)
    assert not service.is_active(False, None, NOW)


def test_plans_default_and_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    ids = [p.id for p in service.plans()]
    assert ids == ["year", "year_plus", "lifetime"]
    assert service.plan_by_id("lifetime").days is None
    monkeypatch.setenv("SUPPORTER_YEAR_PLUS_USD", "0")
    monkeypatch.setenv("SUPPORTER_YEAR_USD", "7.5")
    get_settings.cache_clear()
    plans = {p.id: p for p in service.plans()}
    assert "year_plus" not in plans
    assert str(plans["year"].usd) == "7.5"
    assert service.plan_by_id("year_plus") is None


RAW = b'{"b":1.10,"a":{"d":0.00000017,"c":"x"},"order_id":"o-1","e":null,"f":true,"n":5}'
# Posortowane klucze, liczby w zapisie, w jakim przyszly.
CANON_TOKENS = '{"a":{"c":"x","d":0.00000017},"b":1.10,"e":null,"f":true,"n":5,"order_id":"o-1"}'


def test_canonical_keeps_number_tokens() -> None:
    variants = nowpayments.canonical_variants(RAW)
    assert variants[0] == CANON_TOKENS
    # Zapas: zwykle json.dumps z dokumentacji operatora (liczby po przejsciu przez float).
    assert '{"a":{"c":"x","d":1.7e-07},"b":1.1,"e":null,"f":true,"n":5,"order_id":"o-1"}' in variants


def test_signature_accepts_both_canonical_forms() -> None:
    secret = "ipn-secret"
    for text in nowpayments.canonical_variants(RAW):
        assert nowpayments.verify_signature(RAW, nowpayments.sign(text, secret), secret)
    assert nowpayments.verify_signature(RAW, nowpayments.sign(CANON_TOKENS, secret).upper(), secret)


def test_signature_rejects_tampering_and_missing() -> None:
    secret = "ipn-secret"
    sig = nowpayments.sign(CANON_TOKENS, secret)
    assert not nowpayments.verify_signature(RAW.replace(b'"n":5', b'"n":50'), sig, secret)
    assert not nowpayments.verify_signature(RAW, sig, "other-secret")
    assert not nowpayments.verify_signature(RAW, None, secret)
    assert not nowpayments.verify_signature(RAW, sig, "")
    assert not nowpayments.verify_signature(b"not json", sig, secret)


def test_grant_statuses_do_not_include_partial() -> None:
    assert "finished" in service.GRANT_STATUSES
    assert "partially_paid" not in service.GRANT_STATUSES
    assert "waiting" not in service.GRANT_STATUSES
