"""Przepisuje okladki pandanetwork (i*.wp.com) na Adult Empire wg stable_poster_url.

Import robi to dla nowych filmow, ale gdy regula sie rozszerza (2026-10-18: numery bez
"h" z katalogow od 2026/10), istniejace filmy trzeba poprawic osobno. Stare adresy ida do
tabeli kopii (movies_poster_backup_<data>), zeby mozna bylo cofnac.

  python3 /srv/scripts/rewrite_panda_posters.py            # dry-run
  python3 /srv/scripts/rewrite_panda_posters.py --apply
"""
from __future__ import annotations

import argparse
from datetime import date

from sqlalchemy import text

from app.db import session_scope
from app.normalize.movies import stable_poster_url


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    backup = f"movies_poster_backup_{date.today():%Y%m%d}"

    with session_scope() as s:
        rows = s.execute(text("SELECT id, poster_url FROM movies WHERE poster_url ~ 'pandanetwork'")).all()
        changes = [(r.id, r.poster_url, stable_poster_url(r.poster_url)) for r in rows]
        changes = [c for c in changes if c[2] != c[1]]
        print(f"okladek pandanetwork: {len(rows)}, do przepisania: {len(changes)}")
        for _, old, new in changes[:5]:
            print("  ", old[-70:], "->", new)
        if not args.apply or not changes:
            return
        s.execute(text(f"CREATE TABLE IF NOT EXISTS {backup} (id uuid PRIMARY KEY, poster_url text)"))
        for mid, old, new in changes:
            s.execute(text(f"INSERT INTO {backup} (id, poster_url) VALUES (:i, :o) ON CONFLICT (id) DO NOTHING"),
                      {"i": mid, "o": old})
            s.execute(text("UPDATE movies SET poster_url = :n WHERE id = :i"), {"n": new, "i": mid})
        print(f"przepisane: {len(changes)}, kopia w {backup}")


if __name__ == "__main__":
    main()
