"""Indeks kawalkow phasha (migracja 0070): uklad kawalkow i zapytanie w find_by_phash_within."""
import random
import re
from pathlib import Path
from types import SimpleNamespace

from app.resolve import scene_match
from app.resolve.scene_match import PHASH_BAND_MAX_HAMMING, PHASH_BANDS, find_by_phash_within

MIGRATION = Path(__file__).parent.parent / "alembic" / "versions" / "20261201_0070_phash_bands_idx.py"


def _keys(value: int) -> set[int]:
    bits = f"{value:064b}"
    return {i * 4096 + int(bits[start - 1:start - 1 + n], 2) for i, (start, n) in enumerate(PHASH_BANDS)}


def test_bands_cover_64_bits_without_overlap():
    covered = [b for start, n in PHASH_BANDS for b in range(start, start + n)]
    assert sorted(covered) == list(range(1, 65))
    assert len(PHASH_BANDS) == PHASH_BAND_MAX_HAMMING + 1


def test_migration_uses_same_bands():
    sql = MIGRATION.read_text(encoding="utf-8")
    found = [(int(a), int(b)) for a, b in re.findall(r"substring\(b from (\d+) for (\d+)\)", sql)]
    assert tuple(found) == PHASH_BANDS


def test_up_to_five_flipped_bits_share_a_band():
    rnd = random.Random(1)
    for _ in range(3000):
        v = rnd.getrandbits(64)
        w = v
        for b in rnd.sample(range(64), rnd.randint(0, PHASH_BAND_MAX_HAMMING)):
            w ^= 1 << b
        assert _keys(v) & _keys(w)


class _Session:
    def __init__(self):
        self.sql = []

    def execute(self, stmt, params=None):
        self.sql.append(str(stmt))
        # Pierwsze zapytanie to czarna lista (brak), drugie szukanie: brak trafienia.
        return SimpleNamespace(first=lambda: None)


def test_query_uses_band_index_up_to_threshold(monkeypatch):
    s = _Session()
    assert find_by_phash_within(s, phash="ab" * 8, max_hamming=5) is None
    assert "phash_bands(value) && phash_bands(:phash)" in s.sql[-1]

    s = _Session()
    assert find_by_phash_within(s, phash="ab" * 8, max_hamming=6) is None
    assert "phash_bands" not in s.sql[-1]
    assert scene_match.PHASH_BAND_MAX_HAMMING == 5
