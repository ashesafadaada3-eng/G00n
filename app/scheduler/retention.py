"""Retencja tabel, ktore rosna bez konca. Jedno zadanie dziennie, kasowanie paczkami.

- merge_candidates: `pending` bylo kolejka do recznego przegladu w /ui, z ktorej nikt nie
  korzystal (2 mln wierszy, 0 rozstrzygniec, 2026-10-25); od 2026-11-09 resolwery jej nie
  zapisuja, zostaje tylko pamiec bulk_dedup "para juz oceniona", wiec po 30 dniach para
  najwyzej zostanie oceniona jeszcze raz.
  `auto_merged` to slad scalen dla scripts/audit_false_merges.py, trzymamy 90 dni.
  `rejected` i `merged` zostaja: blokuja ponowna ocene pary.
- ingest_runs: ok. 52 tys. wierszy na dobe. Ingest czyta ostatni udany przebieg zrodla
  o tej samej etykiecie (delta TPDB/StashDB od tej daty, od 2.11.2026 po etykiecie), wiec
  ten wiersz zostaje niezaleznie od wieku.
- playback_events: telemetria odtwarzania, ranking zrodel patrzy na 7 dni.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from app.db import session_scope

log = logging.getLogger(__name__)

_BATCH = 50_000

_DELETES: dict[str, str] = {
    "merge_candidates_pending": """
        DELETE FROM merge_candidates WHERE id IN (
          SELECT id FROM merge_candidates
          WHERE status = 'pending' AND created_at < now() - interval '30 days'
          LIMIT :batch)
    """,
    "merge_candidates_auto_merged": """
        DELETE FROM merge_candidates WHERE id IN (
          SELECT id FROM merge_candidates
          WHERE status = 'auto_merged' AND created_at < now() - interval '90 days'
          LIMIT :batch)
    """,
    # NOT EXISTS zamiast NOT IN: lista ostatnich udanych przebiegow ma ok. 900 tys.
    # identyfikatorow (etykiety performer-driven sa per osoba) i nie miesci sie w work_mem,
    # wiec NOT IN porownywal kazdy stary wiersz z cala lista. Zadanie szlo 95-115 min
    # i co dzien wpadalo w limit 30 min (GOON-A0). Anty-join na id: ok. 8 s na paczke.
    "ingest_runs": """
        DELETE FROM ingest_runs WHERE id IN (
          SELECT r.id FROM ingest_runs r
          WHERE r.started_at < now() - interval '60 days'
            AND NOT EXISTS (
              SELECT 1 FROM (
                SELECT DISTINCT ON (source_id, label) id FROM ingest_runs
                WHERE status = 'success' AND finished_at IS NOT NULL
                ORDER BY source_id, label, finished_at DESC) k
              WHERE k.id = r.id)
          LIMIT :batch)
    """,
    "playback_events": """
        DELETE FROM playback_events WHERE id IN (
          SELECT id FROM playback_events
          WHERE created_at < now() - interval '30 days'
          LIMIT :batch)
    """,
}


def run_retention() -> dict[str, int]:
    out: dict[str, int] = {}
    for name, sql in _DELETES.items():
        total = 0
        while True:
            with session_scope() as session:
                n = session.execute(text(sql), {"batch": _BATCH}).rowcount or 0
            total += n
            if n < _BATCH:
                break
        out[name] = total
    log.info("[retention] %s", out)
    return out
