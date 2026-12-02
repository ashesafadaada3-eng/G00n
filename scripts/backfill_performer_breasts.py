"""Jednorazowe uzupelnienie biustu modelek z StashDB i TPDB (migracja 0066, 22.11.2026).

Nowe sceny niosa te dane same (TPDB `parent.extras.cupsize`, StashDB `cup_size`), ale osoby
dodane wczesniej trzeba dopytac. Najpierw StashDB (40 osob na zapytanie przez aliasy
GraphQL), potem TPDB `/performers/{id}` po jednej, tylko dla osob, ktorym nadal czegos brakuje.
Pola tylko uzupelniamy, jak w performer_resolver. `breasts_checked_at` znaczy przepytane,
wiec przerwany przebieg rusza od miejsca, w ktorym stanal.

    python3 scripts/backfill_performer_breasts.py [--limit N] [--phase stash|tpdb|all] [--dry-run]
"""
from __future__ import annotations

import argparse
import logging
import time
import uuid
from datetime import UTC, datetime

import httpx
from sqlalchemy import text

from app.config import get_settings
from app.db import session_scope
from app.normalize.breasts import cup_rank, parse_cup, stash_breast_type, tpdb_breast_type

log = logging.getLogger("backfill_breasts")

_STASH_BATCH = 40
_TPDB_PAUSE_SEC = 0.25

# Kobiety i osoby trans/niebinarne ze scenami; mezczyzn pomijamy (bazy nie podaja im miseczki).
_CANDIDATES_SQL = """
    select p.id, r.external_id
    from performers p
    join performer_external_refs r on r.performer_id = p.id
    join sources s on s.id = r.source_id and s.name = :src
    where p.scene_count > 0
      and (p.gender is null or p.gender <> 'male')
      and p.breasts_checked_at is null
      and (cast(:phase as text) = 'stash' or p.cup_size is null or p.breast_type is null)
    order by p.scene_count desc, p.id
    limit :limit
"""


def _apply(db, pid: uuid.UUID, cup: str | None, band: int | None, kind: str | None,
           dry: bool) -> bool:
    """Uzupelnij puste pola; True, gdy cos doszlo."""
    if not (cup or band or kind):
        return False
    if dry:
        return True
    res = db.execute(text("""
        update performers set
          cup_size = coalesce(cup_size, :cup),
          cup_rank = coalesce(cup_rank, :rank),
          band_size = coalesce(band_size, :band),
          breast_type = coalesce(breast_type, :kind)
        where id = :id
          and (cup_size is null and cast(:cup as text) is not null
               or band_size is null and cast(:band as int) is not null
               or breast_type is null and cast(:kind as text) is not null)
    """), {"id": pid, "cup": cup, "rank": cup_rank(cup), "band": band, "kind": kind})
    return res.rowcount > 0


def _mark_checked(db, ids: list[uuid.UUID], dry: bool) -> None:
    if ids and not dry:
        db.execute(text("update performers set breasts_checked_at = :now where id = any(:ids)"),
                   {"now": datetime.now(UTC), "ids": ids})


def run_stash(limit: int, dry: bool) -> dict:
    s = get_settings()
    client = httpx.Client(timeout=60, headers={"ApiKey": s.stashdb_api_key or ""})
    with session_scope() as db:
        rows = db.execute(text(_CANDIDATES_SQL), {"src": "stashdb", "phase": "stash", "limit": limit}).all()
    stats = {"asked": 0, "filled": 0, "errors": 0}
    for i in range(0, len(rows), _STASH_BATCH):
        chunk = rows[i:i + _STASH_BATCH]
        parts = [
            f'p{n}: findPerformer(id: "{ext}") {{ cup_size band_size breast_type }}'
            for n, (_pid, ext) in enumerate(chunk)
            if ext and '"' not in ext
        ]
        try:
            r = client.post(s.stashdb_graphql_url, json={"query": "{ " + " ".join(parts) + " }"})
            r.raise_for_status()
            data = r.json().get("data") or {}
        except Exception as e:  # noqa: BLE001
            stats["errors"] += 1
            log.warning("stashdb batch %d failed: %s", i, e)
            time.sleep(10)
            continue
        with session_scope() as db:
            for n, (pid, _ext) in enumerate(chunk):
                d = data.get(f"p{n}") or {}
                band = d.get("band_size") if isinstance(d.get("band_size"), int) else None
                if band is not None and not 26 <= band <= 50:
                    band = None
                if _apply(db, pid, parse_cup(d.get("cup_size"))[0], band,
                          stash_breast_type(d.get("breast_type")), dry):
                    stats["filled"] += 1
            stats["asked"] += len(chunk)
        if (i // _STASH_BATCH) % 25 == 0:
            log.info("stash %d/%d %s", i + len(chunk), len(rows), stats)
        time.sleep(0.5)
    # Znacznik stawia dopiero faza TPDB (albo koniec, gdy osoba nie ma refu TPDB).
    return stats


def run_tpdb(limit: int, dry: bool) -> dict:
    s = get_settings()
    client = httpx.Client(
        base_url=s.tpdb_base_url.rstrip("/"), timeout=30,
        headers={"Authorization": f"Bearer {s.tpdb_api_token}", "Accept": "application/json"},
    )
    with session_scope() as db:
        rows = db.execute(text(_CANDIDATES_SQL), {"src": "tpdb", "phase": "tpdb", "limit": limit}).all()
    stats = {"asked": 0, "filled": 0, "errors": 0, "missing": 0}
    for n, (pid, ext) in enumerate(rows, 1):
        extras = None
        for attempt in range(3):
            try:
                r = client.get(f"/performers/{ext}")
                if r.status_code == 429:
                    time.sleep(30 * (attempt + 1))
                    continue
                if r.status_code == 404:
                    stats["missing"] += 1
                    extras = {}
                    break
                r.raise_for_status()
                extras = (r.json().get("data") or {}).get("extras") or {}
                break
            except Exception as e:  # noqa: BLE001
                log.warning("tpdb %s failed: %s", ext, e)
                time.sleep(5)
        if extras is None:
            stats["errors"] += 1
            continue
        cup, band = parse_cup(extras.get("cupsize"))
        with session_scope() as db:
            if _apply(db, pid, cup, band, tpdb_breast_type(extras.get("fake_boobs")), dry):
                stats["filled"] += 1
            _mark_checked(db, [pid], dry)
        stats["asked"] += 1
        if n % 500 == 0:
            log.info("tpdb %d/%d %s", n, len(rows), stats)
        time.sleep(_TPDB_PAUSE_SEC)
    return stats


def mark_rest(dry: bool) -> int:
    """Osoby bez refu TPDB, ktore przeszly StashDB: dalej nie ma kogo pytac."""
    if dry:
        return 0
    with session_scope() as db:
        res = db.execute(text("""
            update performers p set breasts_checked_at = now()
            where p.breasts_checked_at is null and p.scene_count > 0
              and (p.gender is null or p.gender <> 'male')
              and exists (select 1 from performer_external_refs r join sources s on s.id = r.source_id
                          where r.performer_id = p.id and s.name = 'stashdb')
              and not exists (select 1 from performer_external_refs r join sources s on s.id = r.source_id
                              where r.performer_id = p.id and s.name = 'tpdb')
        """))
        return res.rowcount


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=100_000)
    ap.add_argument("--phase", choices=("stash", "tpdb", "all"), default="all")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if a.phase in ("stash", "all"):
        log.info("stash done %s", run_stash(a.limit, a.dry_run))
    if a.phase in ("tpdb", "all"):
        log.info("tpdb done %s", run_tpdb(a.limit, a.dry_run))
    if a.phase == "all":
        log.info("marked without tpdb ref: %d", mark_rest(a.dry_run))


if __name__ == "__main__":
    main()
