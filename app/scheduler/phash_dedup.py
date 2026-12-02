"""Dedup po miniaturze: ten sam obrazek, wspolna osoba i ta sama dlugosc.

Resolver porownuje phash tylko przy ingescie, a wiekszosc scen dostaje go pozniej
(`phash_backfill`), wiec dwie kopie tej samej sceny nigdy sie juz nie spotykaly. Zadne z
cyklicznych zadan nie patrzylo na miniature: 5211 par o identycznym phashu ze wspolna osoba i
dlugoscia co do 3 s w scenach z ostatnich 14 dni, proba 24 pary = ta sama scena (5.11.2026).

Rowny phash to za malo: identyczne dla oka miniatury z dwoch tubow roznia sie o kilka bitow, bo
kazdy skaluje i kompresuje po swojemu (zgloszenie 49d7fc85: 4 bity). Proby wedlug odleglosci:
do 6 bitow nie widac pomylek; 8-10 bitow dobre przy pelnych scenach, a przy krotkich (do 20 min)
pojawiaja sie rozne skroty tej samej produkcji o rownej dlugosci, stad dwa progi.

Wyzsze progi celowo nie wchodza: tu scalamy, a tego nie da sie cofnac.
Zasady przemialu: scripts/merge_phash_exact_dupes.py i wartosci w phash_blacklist.

Od 14.11.2026 (zgloszenie 8d69480f) dwie rzeczy wiecej:
- okno obejmuje tez sceny, ktorym phash dopisala niedawno kolejka `phash_backfill` (wczesniej
  liczyla sie tylko data powstania sceny, wiec phash dopisany starej scenie nic nie dawal);
- pary bez dlugosci po ktorejs stronie (60% xmoviesforyou, 76% galaxyporn): identyczny phash,
  wspolna osoba i zadnej wspolnej tuby. Rowny phash, bo bez dlugosci nie ma drugiego sygnalu;
  przemial 13-14.11 z tymi zasadami przejrzany na probkach bez pomylek.
"""
from __future__ import annotations

import logging
import uuid as _u
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.db import session_scope
from app.resolve.scene_merge import merge_scenes
from app.resolve.scoring import series_mismatch_strength

log = logging.getLogger(__name__)

_MIN_DURATION_SEC = 300
_MAX_DURATION_DIFF = 3
_MAX_BITS = 6
_MAX_BITS_LONG = 10
_LONG_SEC = 1200
_MAX_MERGES_PER_RUN = 5000

#: Kolejka phash dopisuje do 77 tys. odciskow na dobe, wiec jej okno jest krotsze niz okno scen.
_BACKFILL_WINDOW_DAYS = 3

# Sceny z okna: nowe albo z phashem dopisanym niedawno przez kolejke.
_WINDOW_CTE = """
win AS (
  SELECT s.id FROM scenes s WHERE s.created_at >= :start AND s.created_at < :end
  UNION
  SELECT q.scene_id FROM phash_backfill_queue q WHERE q.done_at >= :bstart AND q.done_at < :end
)"""

_PAIRS_SQL = """
WITH""" + _WINDOW_CTE + """, r AS MATERIALIZED (
  SELECT s.id, s.duration_sec, sp.performer_id, f.value
  FROM win JOIN scenes s ON s.id = win.id
  JOIN scene_performers sp ON sp.scene_id = s.id
  JOIN scene_fingerprints f ON f.scene_id = s.id AND f.kind = 'phash' AND length(f.value) = 16
  WHERE s.duration_sec >= :min_dur
    AND NOT EXISTS (SELECT 1 FROM phash_blacklist b WHERE b.value = f.value)
)
SELECT r.id AS a, s2.id AS b,
       min(bit_count(('x' || r.value)::bit(64) # ('x' || f2.value)::bit(64))) AS bits,
       min(least(r.duration_sec, s2.duration_sec)) AS dur
FROM r
JOIN scene_performers sp2 ON sp2.performer_id = r.performer_id AND sp2.scene_id <> r.id
JOIN scenes s2 ON s2.id = sp2.scene_id
              AND s2.duration_sec BETWEEN r.duration_sec - :diff AND r.duration_sec + :diff
JOIN scene_fingerprints f2 ON f2.scene_id = s2.id AND f2.kind = 'phash' AND length(f2.value) = 16
WHERE NOT EXISTS (SELECT 1 FROM phash_blacklist b WHERE b.value = f2.value)
GROUP BY 1, 2
HAVING min(bit_count(('x' || r.value)::bit(64) # ('x' || f2.value)::bit(64)))
       <= CASE WHEN min(least(r.duration_sec, s2.duration_sec)) >= :long_sec THEN :bits_long ELSE :bits END
"""

# Bez dlugosci po ktorejs stronie: tylko identyczny phash (po indeksie value), wspolna osoba
# i zadna wspolna tuba (dwa wpisy jednego katalogu to dwie sceny). Ok. 7 min na 21 dniach.
_PAIRS_NO_DURATION_SQL = """
WITH""" + _WINDOW_CTE + """, r AS MATERIALIZED (
  SELECT s.id, s.duration_sec, f.value
  FROM win JOIN scenes s ON s.id = win.id
  JOIN scene_fingerprints f ON f.scene_id = s.id AND f.kind = 'phash' AND length(f.value) = 16
  WHERE NOT EXISTS (SELECT 1 FROM phash_blacklist b WHERE b.value = f.value)
)
SELECT DISTINCT r.id AS a, f2.scene_id AS b, 0 AS bits, NULL::int AS dur
FROM r
JOIN scene_fingerprints f2 ON f2.value = r.value AND f2.kind = 'phash' AND f2.scene_id <> r.id
JOIN scenes s2 ON s2.id = f2.scene_id
WHERE (r.duration_sec IS NULL OR s2.duration_sec IS NULL)
  AND EXISTS (SELECT 1 FROM scene_performers a JOIN scene_performers b ON b.performer_id = a.performer_id
              WHERE a.scene_id = r.id AND b.scene_id = f2.scene_id)
  AND NOT EXISTS (SELECT 1 FROM playback_sources p1 JOIN playback_sources p2 ON p2.origin = p1.origin
                  WHERE p1.scene_id = r.id AND p2.scene_id = f2.scene_id)
"""

_SIDES_SQL = """
SELECT s.id, s.title_normalized, s.studio_id IS NOT NULL AS has_studio, s.created_at,
       EXISTS (SELECT 1 FROM scene_external_refs r JOIN sources so ON so.id = r.source_id
               WHERE r.scene_id = s.id AND so.kind IN ('tpdb', 'stashdb')) AS canon,
       (SELECT count(*) FROM playback_sources p WHERE p.scene_id = s.id AND p.dead_at IS NULL) AS live
FROM scenes s WHERE s.id = ANY(:ids)
"""


@dataclass(frozen=True)
class Side:
    id: str
    title_normalized: str
    has_studio: bool
    created_at: datetime
    canon: bool
    live: int


def _keep_rank(s: Side) -> tuple:
    return (not s.canon, not s.has_studio, -s.live, s.created_at)


def choose(a: Side, b: Side) -> tuple[Side, Side] | None:
    """(zostaje, scalana) albo None, gdy pary nie wolno ruszac. Czysta funkcja, bez bazy."""
    # Dwa wpisy z kanonu to dwie sceny w TPDB/StashDB, np. kompilacja z ta sama okladka.
    if a.canon and b.canon:
        return None
    # "Part 2" i "Part 4" maja czesto te sama okladke; BTS i trailer tez nie sa ta scena.
    if series_mismatch_strength(a.title_normalized, b.title_normalized) > 0:
        return None
    keep, drop = sorted((a, b), key=_keep_rank)
    return keep, drop


def plan_pairs(
    session, *, days: int | None = None, start: datetime | None = None, end: datetime | None = None
) -> list[tuple[Side, Side]]:
    """Pary, w ktorych co najmniej jedna scena powstala w oknie (ostatnie `days` dni albo
    [start, end)); druga moze byc dowolnie stara."""
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(days=days or 21)
    bstart = max(start, end - timedelta(days=_BACKFILL_WINDOW_DAYS))
    window = {"start": start, "end": end, "bstart": bstart}
    rows = session.execute(
        text(_PAIRS_SQL),
        {
            **window, "min_dur": _MIN_DURATION_SEC, "diff": _MAX_DURATION_DIFF,
            "long_sec": _LONG_SEC, "bits": _MAX_BITS, "bits_long": _MAX_BITS_LONG,
        },
    ).all()
    rows += session.execute(text(_PAIRS_NO_DURATION_SQL), window).all()
    best: dict[tuple[str, str], int] = {}
    for a, b, bits, _dur in rows:
        key = tuple(sorted((str(a), str(b))))
        best[key] = min(bits, best.get(key, bits))
    ids = sorted({i for key in best for i in key})
    sides: dict[str, Side] = {}
    for start in range(0, len(ids), 2000):
        for r in session.execute(text(_SIDES_SQL), {"ids": [_u.UUID(i) for i in ids[start:start + 2000]]}):
            sides[str(r.id)] = Side(
                id=str(r.id), title_normalized=r.title_normalized or "", has_studio=bool(r.has_studio),
                created_at=r.created_at, canon=bool(r.canon), live=int(r.live or 0),
            )
    plan: list[tuple[Side, Side]] = []
    for (ida, idb), _bits in sorted(best.items(), key=lambda kv: kv[1]):
        a, b = sides.get(ida), sides.get(idb)
        if a and b and (picked := choose(a, b)):
            plan.append(picked)
    return plan


def merge_plan(plan: list[tuple[Side, Side]], *, max_merges: int = _MAX_MERGES_PER_RUN) -> dict[str, int]:
    """Lancuch A~B~C domyka nastepny przebieg: scena juz scalona w tym przebiegu jest pomijana."""
    merged = errors = skipped = 0
    gone: set[str] = set()
    for keep, drop in plan:
        if merged >= max_merges:
            break
        if keep.id in gone or drop.id in gone:
            skipped += 1
            continue
        try:
            with session_scope() as s:
                merge_scenes(s, keep_id=_u.UUID(keep.id), drop_id=_u.UUID(drop.id), resolved_by="phash_dedup")
            gone.add(drop.id)
            merged += 1
        except Exception as e:  # pragma: no cover - obronnie
            errors += 1
            if errors <= 20:
                log.warning("phash_dedup keep %s drop %s: %s", keep.id[:8], drop.id[:8], str(e)[:120])
    return {"pairs": len(plan), "merged": merged, "skipped": skipped, "errors": errors}


def run_phash_dedup(
    *, days: int = 21, commit: bool = True, max_merges: int = _MAX_MERGES_PER_RUN
) -> dict[str, int]:
    """Scal kopie, w ktorych co najmniej jedna scena jest z ostatnich `days` dni."""
    with session_scope() as s:
        plan = plan_pairs(s, days=days)
    result = merge_plan(plan, max_merges=max_merges) if commit else {"pairs": len(plan), "merged": 0}
    log.info("phash_dedup: %s", result)
    return result
