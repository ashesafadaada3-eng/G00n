"""Rozmiar biustu modelki z TPDB i StashDB (filtr na liscie Performers, 22.11.2026).

TPDB podaje `extras.cupsize` jako obwod plus miseczka ("34C", "32DD", czasem sam obwod "36")
i `fake_boobs`, ktore domyslnie jest false, wiec znaczy cos tylko jako true. StashDB podaje
`cup_size` ("DD"), `band_size` (34) i `breast_type` (NATURAL, FAKE, NA).

Miseczki US i UK roznia sie od D w gore (US DDD to mniej wiecej UK E albo F), a bazy mieszaja
oba zapisy. Do filtra wystarcza przyblizona kolejnosc `cup_rank`, w ktorej DD i E sa tym samym
stopniem, a DDD i F nastepnym.
"""
from __future__ import annotations

import re

#: Miseczka -> stopien. Litery spoza tej mapy (literowki, "X") nie daja rozmiaru.
CUP_RANK: dict[str, int] = {
    "AA": 0, "A": 1, "B": 2, "C": 3, "D": 4,
    "DD": 5, "E": 5, "DDD": 6, "F": 6, "FF": 7, "G": 7, "GG": 8, "H": 8,
    "HH": 9, "I": 9, "J": 10, "JJ": 11, "K": 11, "L": 12, "M": 13, "N": 14,
}

#: Przedzialy filtra w apce: klucz w API -> zakres stopni (wlacznie).
CUP_BUCKETS: dict[str, tuple[int, int]] = {
    "ab": (0, 2),     # AA-B
    "cd": (3, 4),     # C-D
    "ddf": (5, 6),    # DD-F
    "g": (7, 99),     # G i wiecej
}

_CUP_RE = re.compile(r"^\s*(\d{2})?\s*([A-Za-z]+)?")


def parse_cup(value: str | None) -> tuple[str | None, int | None]:
    """'34C' -> ('C', 34); '36' -> (None, 36); 'DD' -> ('DD', None); smieci -> (None, None)."""
    if not value:
        return None, None
    m = _CUP_RE.match(str(value))
    if not m:
        return None, None
    band = int(m.group(1)) if m.group(1) else None
    if band is not None and not 26 <= band <= 50:
        band = None
    cup = (m.group(2) or "").upper() or None
    if cup is not None and cup not in CUP_RANK:
        cup = None
    return cup, band


def cup_rank(cup: str | None) -> int | None:
    return CUP_RANK.get(cup) if cup else None


def stash_breast_type(value: str | None) -> str | None:
    v = (value or "").strip().upper()
    if v == "NATURAL":
        return "natural"
    if v == "FAKE":
        return "fake"
    return None


def tpdb_breast_type(fake_boobs) -> str | None:
    # false to w TPDB wartosc domyslna (np. Alaska Rod: TPDB false, StashDB FAKE), wiec
    # o naturalnym biuscie nic nie mowi. Liczy sie tylko true.
    return "fake" if fake_boobs is True else None
