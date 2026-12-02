"""Limity akcji z apki, ktore zmieniaja katalog wszystkim: scalanie, Hide, zdejmowanie
tagow i obsady ze sceny.

Klucz API siedzi w publicznym APK, a device id wybiera klient, wiec poza limitem na
urzadzenie jest tez limit wspolny: petla po identyfikatorach z /scenes nie wytnie katalogu
(przeglad kodu 2.11.2026). Prawdziwy ruch z 30 dni: najwyzej 13 ukryc i 46 zamknietych par
scalen na godzine. Liczniki w pamieci procesu (jeden uvicorn), restart je zeruje.
"""
from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import HTTPException, status

_WINDOW_SEC = 3600
_PER_DEVICE = 40
_GLOBAL = 150

_lock = threading.Lock()
_events: dict[tuple[str, str], deque[float]] = {}


def _hit(key: tuple[str, str], limit: int, now: float) -> bool:
    q = _events.setdefault(key, deque())
    while q and q[0] < now - _WINDOW_SEC:
        q.popleft()
    if len(q) >= limit:
        return False
    q.append(now)
    return True


def check_action(action: str, device_id: str) -> None:
    """429, gdy urzadzenie albo wszyscy razem przekrocza limit akcji w ostatniej godzinie."""
    now = time.time()
    with _lock:
        if len(_events) > 20_000:
            _events.clear()
        if not _hit((action, f"dev:{device_id}"), _PER_DEVICE, now):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many changes, try later")
        if not _hit((action, "*"), _GLOBAL, now):
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too many changes, try later")
