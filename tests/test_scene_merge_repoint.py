"""Oczekujace pary po scaleniu przepinane na keep, nie odrzucane (przeglad kodu 2.11.2026)."""
from __future__ import annotations

import uuid

from app.resolve.scene_merge import repointed_pair

KEEP, DROP, X, Y = (uuid.uuid4() for _ in range(4))


def test_drop_pair_moves_to_keep_in_both_orders():
    taken: set = set()
    assert repointed_pair(DROP, X, keep_id=KEEP, drop_id=DROP, taken=taken) == (KEEP, X)
    assert repointed_pair(Y, DROP, keep_id=KEEP, drop_id=DROP, taken=taken) == (Y, KEEP)
    assert taken == {frozenset((KEEP, X)), frozenset((KEEP, Y))}


def test_merged_pair_itself_becomes_self_pair():
    assert repointed_pair(KEEP, DROP, keep_id=KEEP, drop_id=DROP, taken=set()) is None
    assert repointed_pair(DROP, KEEP, keep_id=KEEP, drop_id=DROP, taken=set()) is None


def test_existing_pair_in_any_order_is_duplicate():
    taken = {frozenset((X, KEEP))}
    assert repointed_pair(DROP, X, keep_id=KEEP, drop_id=DROP, taken=taken) is None


def test_second_candidate_for_same_pair_is_duplicate():
    taken: set = set()
    assert repointed_pair(DROP, X, keep_id=KEEP, drop_id=DROP, taken=taken) == (KEEP, X)
    assert repointed_pair(X, DROP, keep_id=KEEP, drop_id=DROP, taken=taken) is None
