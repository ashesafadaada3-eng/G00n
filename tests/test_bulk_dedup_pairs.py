import itertools
import random
import uuid
from datetime import date, timedelta

from app.scheduler.bulk_dedup import _add_pairs, _cross_source_pairs, _same_release

_D = date(2026, 9, 1)


def test_same_release_date_or_duration():
    assert _same_release(_D, None, _D + timedelta(days=2), None)
    assert _same_release(_D + timedelta(days=2), None, _D, None)
    assert not _same_release(_D, None, _D + timedelta(days=3), None)
    assert _same_release(None, 1800, None, 1830)
    assert not _same_release(None, 1800, None, 1831)
    # Data daleko, ale dlugosc zgodna: wystarczy jedno.
    assert _same_release(_D, 1800, _D + timedelta(days=30), 1810)
    # 0 s to brak dlugosci, nie zgodnosc.
    assert not _same_release(None, 0, None, 0)
    assert not _same_release(None, None, None, None)


def test_add_pairs_normalizes_and_counts():
    a, b, c = sorted(uuid.UUID(int=i) for i in (3, 1, 2))
    dst: set = set()
    assert _add_pairs(dst, [(b, a), (a, b), (c, a)]) == 3
    assert dst == {(a, b), (a, c)}


def _old_pairs(links, kinds, meta):
    """Petla cross-source z bulk_dedup sprzed 3.11.2026, na slownikach zamiast tabel."""
    perf_to_scenes: dict = {}
    for performer_id, scene_id in links:
        perf_to_scenes.setdefault(performer_id, []).append(scene_id)

    def _candidate(a_id, b_id):
        a = meta.get(a_id)
        b = meta.get(b_id)
        if not a or not b:
            return False
        a_studio, a_date, a_dur = a
        b_studio, b_date, b_dur = b
        if a_studio is None or a_studio != b_studio:
            return False
        date_ok = bool(a_date and b_date and abs((a_date - b_date).days) <= 2)
        dur_ok = bool(a_dur and b_dur and abs(a_dur - b_dur) <= 30)
        return date_ok or dur_ok

    seen = set()
    for scene_ids in perf_to_scenes.values():
        tpdb_only = [s for s in scene_ids if kinds.get(s) == {"tpdb"}]
        stash_only = [s for s in scene_ids if kinds.get(s) == {"stashdb"}]
        for a in tpdb_only:
            for b in stash_only:
                pair = (a, b) if a < b else (b, a)
                if pair in seen or not _candidate(a, b):
                    continue
                seen.add(pair)
    return seen


def _sql_rows(links, kinds, meta, rng):
    """To, co oddaje `_CROSS_SOURCE_ROWS_SQL`: grupy (performer, studio) z obiema stronami."""
    rows = []
    for performer_id, scene_id in links:
        k = kinds.get(scene_id)
        studio, rel, dur = meta[scene_id]
        if k in ({"tpdb"}, {"stashdb"}) and studio is not None:
            rows.append((performer_id, studio, next(iter(k)), scene_id, rel, dur))
    rng.shuffle(rows)  # kolejnosc w grupie dowolna, jak w bazie
    rows.sort(key=lambda r: (r[0], r[1]))
    out = []
    for _key, group in itertools.groupby(rows, key=lambda r: (r[0], r[1])):
        group = list(group)
        if {r[2] for r in group} == {"tpdb", "stashdb"}:
            out.extend(group)
    return out


def test_cross_source_pairs_match_old_loop():
    rng = random.Random(20261103)
    studios = [uuid.UUID(int=rng.getrandbits(128)) for _ in range(5)] + [None]
    performers = [uuid.UUID(int=rng.getrandbits(128)) for _ in range(30)]
    kind_choices = [{"tpdb"}, {"stashdb"}, {"tpdb", "stashdb"}, None]
    total = 0
    for _round in range(20):
        scenes = [uuid.UUID(int=rng.getrandbits(128)) for _ in range(250)]
        kinds, meta, links = {}, {}, []
        for sid in scenes:
            k = rng.choice(kind_choices)
            if k is not None:
                kinds[sid] = k
            rel = rng.choice([None, _D + timedelta(days=rng.randint(0, 8))])
            dur = rng.choice([None, 0, rng.randint(1700, 1800)])
            meta[sid] = (rng.choice(studios), rel, dur)
            for p in rng.sample(performers, rng.randint(1, 3)):
                links.append((p, sid))

        new = list(_cross_source_pairs(_sql_rows(links, kinds, meta, rng)))
        assert len(new) == len(set(new))
        assert all(a < b for a, b in new)
        assert set(new) == _old_pairs(links, kinds, meta)
        total += len(new)
    assert total > 100  # test ma co porownywac


def test_pair_through_two_performers_once():
    t, s = uuid.UUID(int=1), uuid.UUID(int=2)
    p1, p2, studio = uuid.UUID(int=10), uuid.UUID(int=11), uuid.UUID(int=20)
    rows = [
        (p1, studio, "tpdb", t, _D, 1800),
        (p1, studio, "stashdb", s, _D, 1800),
        (p2, studio, "stashdb", s, _D, 1800),
        (p2, studio, "tpdb", t, _D, 1800),
    ]
    assert list(_cross_source_pairs(rows)) == [(t, s)]
