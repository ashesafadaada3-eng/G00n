"""Operator platnosci NOWPayments: faktura do oplacenia w przegladarce i podpis powiadomien.

Faktura: POST /v1/invoice z kluczem w `x-api-key`, odpowiedz niesie `invoice_url`, pod ktorym
placacy sam wybiera walute. Powiadomienie (IPN): POST na nasz adres z naglowkiem
`x-nowpayments-sig`, czyli HMAC-SHA512 (sekret IPN) z tresci JSON posortowanej po kluczach
i zapisanej bez spacji. Operator liczy podpis z wlasnego obiektu, wiec liczby musza zostac
w zapisie, w jakim przyszly: 0.00017 po przejsciu przez float potrafi zmienic postac
i podpis przestaje pasowac. Dlatego pierwszy wariant kanoniczny zachowuje oryginalne
tokeny liczb, a zwykle `json.dumps(sort_keys=True)` z ich dokumentacji jest zapasem.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

import httpx

API_BASE = "https://api.nowpayments.io/v1"
PROVIDER = "nowpayments"


class ProviderError(Exception):
    pass


def create_invoice(
    *,
    api_key: str,
    amount_usd: str,
    order_id: str,
    description: str,
    ipn_url: str,
    success_url: str,
    cancel_url: str,
    timeout: float = 20.0,
) -> tuple[str, str]:
    """Zwraca (id faktury, adres strony platnosci)."""
    try:
        r = httpx.post(
            f"{API_BASE}/invoice",
            headers={"x-api-key": api_key},
            json={
                "price_amount": amount_usd,
                "price_currency": "usd",
                "order_id": order_id,
                "order_description": description,
                "ipn_callback_url": ipn_url,
                "success_url": success_url,
                "cancel_url": cancel_url,
            },
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        raise ProviderError(f"request failed: {type(e).__name__}") from e
    if r.status_code >= 400:
        raise ProviderError(f"http {r.status_code}")
    try:
        data = r.json()
    except ValueError as e:
        raise ProviderError("invalid response") from e
    url = data.get("invoice_url")
    if not url:
        raise ProviderError("no invoice_url")
    return str(data.get("id") or ""), str(url)


class _Num(str):
    """Liczba z JSON-a trzymana w oryginalnym zapisie."""


def _canonical(obj: Any) -> str:
    if isinstance(obj, dict):
        return "{" + ",".join(
            json.dumps(k, ensure_ascii=False) + ":" + _canonical(obj[k]) for k in sorted(obj)
        ) + "}"
    if isinstance(obj, list):
        return "[" + ",".join(_canonical(v) for v in obj) + "]"
    if isinstance(obj, _Num):
        return str(obj)
    return json.dumps(obj, ensure_ascii=False)


def canonical_variants(raw: bytes) -> list[str]:
    """Mozliwe postaci tresci, z ktorych operator mogl policzyc podpis."""
    out: list[str] = []
    try:
        out.append(_canonical(json.loads(raw, parse_float=_Num, parse_int=_Num)))
        plain = json.loads(raw)
    except (ValueError, TypeError):
        return []
    for ascii_only in (True, False):
        out.append(json.dumps(plain, sort_keys=True, separators=(",", ":"), ensure_ascii=ascii_only))
    return list(dict.fromkeys(out))


def sign(text: str, secret: str) -> str:
    return hmac.new(secret.encode(), text.encode(), hashlib.sha512).hexdigest()


def verify_signature(raw: bytes, signature: str | None, secret: str) -> bool:
    sig = (signature or "").strip().lower()
    if not sig or not secret:
        return False
    return any(hmac.compare_digest(sign(v, secret), sig) for v in canonical_variants(raw))
