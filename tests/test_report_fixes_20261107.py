"""Zgloszenia i Sentry 7.11.2026: obsada neporn z tytulu "STUDIO - IMIE NAZWISKO"."""
from __future__ import annotations

import pytest

from app.connectors.direct_scrapers.neporn import _cast_from_studio_dash_title


@pytest.mark.parametrize(
    ("title", "cast"),
    [
        ("DIRTYAUDITIONS - CHLOE CHERRY", ["Chloe Cherry"]),
        ("DIRTYAUDITIONS - SUMMER VIXEN AND OCTAVIA RED", ["Summer Vixen", "Octavia Red"]),
        ("TRUEANAL - ASTERIA JADE", ["Asteria Jade"]),
        # Czestszy uklad "Osoba - Tytul": tytul nie moze wejsc jako osoba.
        ("Aidra Fox - Unexpected Dinner Guest", []),
        ("Jonni Darkko - Lucy Mochi", []),
        ("BRAZZERS - BIG TITS AT WORK", []),
        ("TRUEANAL - HOT MILF", []),
        ("Riley Reid- Cum Swallow Compilation", []),
        ("THE YES LIST - PROPOSING ANAL", []),
    ],
)
def test_neporn_cast_from_caps_studio_title(title, cast):
    assert _cast_from_studio_dash_title(title) == cast
