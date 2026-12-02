"""API key authentication.

Klucz przyjmowany z header `X-API-Key` lub `Authorization: Bearer <key>`.
Gdy `settings.api_keys` jest puste, auth jest wyłączony (dev mode).

Dodatkowo (anti-tamper): gdy `ALLOWED_APP_SIG_HASH` jest ustawione, każdy request
musi zawierać `X-App-Signature` z SHA256 (hex) signing certu APK. Mismatch → 403.
Re-packaging APK innym keystorem (debug → release) wykryty natychmiast.
"""
from __future__ import annotations

import hmac

from fastapi import Header, HTTPException, status

from app.config import get_settings


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
    x_app_signature: str | None = Header(default=None, alias="X-App-Signature"),
) -> None:
    settings = get_settings()

    if settings.app_sig_check_enabled:
        sig = (x_app_signature or "").strip().lower().replace(":", "")
        if not sig or sig not in settings.allowed_app_sig_hashes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="invalid or missing app signature",
            )

    if not settings.auth_enabled:
        return  # local/dev, wszystko otwarte

    candidate: str | None = None
    if x_api_key:
        candidate = x_api_key.strip()
    elif authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()

    if not candidate or candidate not in settings.api_keys:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )


def require_admin_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> None:
    """Endpointy administracyjne: klucz z ADMIN_API_KEYS. Klucz z API_KEYS jest w publicznym
    APK, a z nim kazdy czytal cudze zgloszenia ze zrzutami i odpisywal w apce dowolnemu
    urzadzeniu (przeglad kodu 2.11.2026). Uzywac razem z require_api_key."""
    settings = get_settings()
    if not settings.auth_enabled:
        return  # local/dev
    candidate = (x_api_key or "").strip()
    if not candidate and authorization and authorization.lower().startswith("bearer "):
        candidate = authorization[7:].strip()
    if not candidate or not any(
        hmac.compare_digest(candidate, k) for k in settings.admin_api_keys
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="admin key required")
