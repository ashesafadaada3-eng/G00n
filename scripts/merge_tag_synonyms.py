"""Scalanie tagow-synonimow z app/normalize/tag_synonyms.py (prosba Jana 18.11.2026).

Dla kazdej pary wariant -> tag, ktory zostaje: przypisania w scene_tags, movie_tags i
blacklisted_tags (ukryte na urzadzeniach) przechodza na tag docelowy, duplikaty znikaja,
dzieci (parent_tag_id) przechodza, liczniki wertykali wariantu znikaja (odswiezy je
refresh_taxonomy_counts), a sam wariant jest kasowany.

Kopia do cofniecia: tabele *_tagsyn_bak_20261118 (wiersze tags i wszystkie przypisania
wariantow sprzed zmiany). Porcjami po BATCH wierszy z commitem, zeby nie trzymac dlugich
blokad na 7 GB scene_tags.

Przed przebiegiem musi juz dzialac kod z mapa (api i worker po restarcie), inaczej import
odtworzy skasowane warianty.

Uzycie (na VPS):
  docker compose exec -T worker python3 scripts/merge_tag_synonyms.py --dry-run
  docker compose exec -T worker python3 scripts/merge_tag_synonyms.py [--only big-boobs]
"""
from __future__ import annotations

import argparse
import os
import time

from sqlalchemy import text

from app.db import session_scope
from app.normalize.tag_synonyms import TAG_SYNONYMS

BAK = "_tagsyn_bak_20261118"
BATCH = 20_000


def _backup_tables(s) -> None:
    for t in ("tags", "scene_tags", "movie_tags", "blacklisted_tags"):
        s.execute(text(f"CREATE TABLE IF NOT EXISTS {t}{BAK} AS SELECT * FROM {t} WHERE false"))


def _loop(s, sql: str, params: dict, pause: float) -> int:
    total = 0
    while True:
        n = s.execute(text(sql), params).rowcount or 0
        s.commit()
        total += n
        if n < BATCH:
            return total
        time.sleep(pause)


def _merge_link_table(s, table: str, owner: str, drop, keep, pause: float) -> tuple[int, int]:
    """Duplikaty (wlasciciel ma juz keep) kasuje, reszte przepina. Zwraca (skasowane, przepiete)."""
    params = {"drop": drop, "keep": keep, "n": BATCH}
    deduped = _loop(
        s,
        f"""DELETE FROM {table} WHERE ctid IN (
              SELECT d.ctid FROM {table} d
              WHERE d.tag_id = :drop AND EXISTS (
                SELECT 1 FROM {table} k WHERE k.{owner} = d.{owner} AND k.tag_id = :keep)
              LIMIT :n)""",
        params,
        pause,
    )
    moved = _loop(
        s,
        f"""UPDATE {table} SET tag_id = :keep WHERE ctid IN (
              SELECT d.ctid FROM {table} d
              WHERE d.tag_id = :drop AND NOT EXISTS (
                SELECT 1 FROM {table} k WHERE k.{owner} = d.{owner} AND k.tag_id = :keep)
              LIMIT :n)""",
        params,
        pause,
    )
    # Import rownolegle dopisal keep tam, gdzie zostal drop: to juz duplikat.
    deduped += s.execute(text(f"DELETE FROM {table} WHERE tag_id = :drop"), {"drop": drop}).rowcount or 0
    s.commit()
    return deduped, moved


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", help="tylko ten wariant (slug)")
    ap.add_argument("--pause", type=float, default=0.3, help="przerwa miedzy porcjami [s]")
    args = ap.parse_args()

    pairs = {d: k for d, k in TAG_SYNONYMS.items() if not args.only or d == args.only}
    with session_scope() as s:
        rows = s.execute(
            text("SELECT slug, id, coalesce(scene_count, 0) FROM tags WHERE slug = ANY(:sl)"),
            {"sl": list(set(pairs) | set(pairs.values()))},
        ).all()
    by_slug = {slug: (tid, n) for slug, tid, n in rows}
    todo = [(d, k) for d, k in pairs.items() if d in by_slug and k in by_slug]
    missing = [(d, k) for d, k in pairs.items() if (d, k) not in todo]
    todo.sort(key=lambda p: by_slug[p[0]][1])  # najmniejsze najpierw
    print(f"par do scalenia: {len(todo)}, pominiete (brak tagu): {len(missing)} {missing[:10]}", flush=True)
    if args.dry_run:
        for d, k in todo:
            print(f"  {d} ({by_slug[d][1]}) -> {k} ({by_slug[k][1]})")
        return

    with session_scope() as s:
        _backup_tables(s)
        s.commit()
        for i, (d, k) in enumerate(todo, 1):
            drop, keep = by_slug[d][0], by_slug[k][0]
            t0 = time.time()
            p = {"drop": drop}
            s.execute(text(f"INSERT INTO tags{BAK} SELECT * FROM tags WHERE id = :drop"), p)
            for t in ("scene_tags", "movie_tags", "blacklisted_tags"):
                s.execute(text(f"INSERT INTO {t}{BAK} SELECT * FROM {t} WHERE tag_id = :drop"), p)
            s.commit()
            sd, sm = _merge_link_table(s, "scene_tags", "scene_id", drop, keep, args.pause)
            md, mm = _merge_link_table(s, "movie_tags", "movie_id", drop, keep, args.pause)
            bd, bm = _merge_link_table(s, "blacklisted_tags", "device_id", drop, keep, args.pause)
            s.execute(text("UPDATE tags SET parent_tag_id = :keep WHERE parent_tag_id = :drop"), {"drop": drop, "keep": keep})
            s.execute(text("DELETE FROM tag_vertical_counts WHERE tag_id = :drop"), p)
            s.execute(
                text("UPDATE tags SET scene_count = coalesce(scene_count, 0) + :n WHERE id = :keep"),
                {"n": sm, "keep": keep},
            )
            s.execute(text("DELETE FROM tags WHERE id = :drop"), p)
            s.commit()
            print(
                f"[{i}/{len(todo)}] {d} -> {k}: scene_tags +{sm} dup {sd}, movie_tags +{mm} dup {md},"
                f" ukryte +{bm} dup {bd}, {time.time() - t0:.1f} s, load {os.getloadavg()[0]:.1f}",
                flush=True,
            )
            if os.getloadavg()[0] > 8:
                print("load > 8, przerwa 60 s", flush=True)
                time.sleep(60)


if __name__ == "__main__":
    main()
