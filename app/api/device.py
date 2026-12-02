"""Per-device scoping stanu usera (favorites / play-progress / blacklisty).

Publiczna instancja Goon nie ma kont. Wcześniej cały stan usera był GLOBALNY w DB →
nowi użytkownicy widzieli/nadpisywali ulubione, watched-badge i blacklisty Jana
(bug 2026-06-08). Apka generuje raz UUID instalacji (SecureStore) i wysyła go w
nagłówku `X-Device-Id`; backend scope'uje wszystkie tabele stanu po `device_id`.

Stare wiersze (sprzed migracji) mają `device_id = LEGACY_DEVICE`. Klient bez nagłówka
(stara wersja apki przed OTA) trafia również na LEGACY_DEVICE, czyli dostaje dawną
współdzieloną pulę, dopóki nie zaktualizuje bundla. Dawny `/me/adopt-legacy` (przepinanie
LEGACY rows na konkretne device) usunięty 2026-10-23, patrz app/api/me.py.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import Header

# Sentinel dla wierszy sprzed device-scopingu + klientów bez nagłówka.
LEGACY_DEVICE = "legacy-shared"


def get_device_id(
    x_device_id: Annotated[str | None, Header(alias="X-Device-Id")] = None,
) -> str:
    """Zwraca device_id z nagłówka `X-Device-Id` (przycięty do 64 znaków).
    Brak/empty → LEGACY_DEVICE (kompat ze starymi klientami)."""
    v = (x_device_id or "").strip()
    return v[:64] if v else LEGACY_DEVICE
