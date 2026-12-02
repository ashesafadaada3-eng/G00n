"""Ktore zapytania API mierzymy w Sentry (czas odpowiedzi, 24.11.2026).

Mierzymy tylko to, na co czeka czlowiek w apce: listy, szczegoly sceny, rozwiazanie linku.
Bez tego limit spanow konczyl sie w polowie miesiaca (10-20.11.2026 Sentry odrzucal wszystko)
i zjadaly go rzeczy bez wartosci dla opoznien:
  - strony SEO dla robotow (/scene/, /p/, mapa strony): ok. 1/3 wszystkich spanow,
  - proxy miniatur i wideo (/proxy/...): czas proxy wideo to dlugosc streamowania,
  - zapis postepu ogladania co kilka sekund i telemetria (/progress, /playback-events,
    /clips/events), aktualizacje OTA.
Gdy apka zaczela pomiar (naglowek sentry-trace), serwer idzie za jej decyzja, zeby slad
telefon -> API byl kompletny.
"""
from __future__ import annotations

import re
from typing import Any

_UNTRACED_PREFIXES = (
    "/proxy/",
    "/expo-updates/",
    "/playback-events",
    "/clips/events",
    "/sitemap",
    "/scene/",
    "/p/",
    "/studio/",
)
_UNTRACED_EXACT = frozenset({"/", "/get", "/2257", "/robots.txt", "/health", "/healthz"})
_PROGRESS_RE = re.compile(r"^/(?:scenes|movies)/[^/]+/progress$")


def is_untraced_path(path: str) -> bool:
    return (
        path in _UNTRACED_EXACT
        or path.endswith(".html")
        or path.startswith(_UNTRACED_PREFIXES)
        or bool(_PROGRESS_RE.match(path))
    )


def traces_sampler(ctx: dict[str, Any], default_rate: float) -> float:
    scope = ctx.get("asgi_scope") or {}
    path = scope.get("path") or ""
    if is_untraced_path(path):
        return 0.0
    parent = ctx.get("parent_sampled")
    if parent is not None:
        return 1.0 if parent else 0.0
    return default_rate
