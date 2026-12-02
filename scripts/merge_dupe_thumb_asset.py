"""One-shot merge tube-dupów po asset-id miniatury (rodzina hdporn.gg / fullmovies.xxx).

Logika współdzielona ze schedulerem: app/scheduler/thumb_dedup.py (job
`_job_dedup` woła to samo periodycznie). Pełny opis sygnatury i guardów
w tamtym module.

Użycie (kontener worker):
  python scripts/merge_dupe_thumb_asset.py [STUDIO_ID] [--commit]
Bez STUDIO_ID = global. Bez --commit = dry-run (lista par, nic nie scala).
"""
from __future__ import annotations

import sys

from app.scheduler.thumb_dedup import _groups, run_thumb_asset_dedup


def main() -> None:
    commit = "--commit" in sys.argv
    studio = next((a for a in sys.argv[1:] if not a.startswith("--") and len(a) >= 32), None)

    if not commit:
        groups = _groups(studio)
        pairs = sum(len(g) - 1 for g in groups)
        print(f"studio={studio or 'ALL'} groups={len(groups)} merges={pairs} commit=False", flush=True)
        for g in groups:
            for drop in g[1:]:
                print(f"  [dry] keep {g[0][:8]} <- drop {drop[:8]}")
        return

    res = run_thumb_asset_dedup(studio_id=studio, commit=True)
    print(f"studio={studio or 'ALL'} {res}", flush=True)


if __name__ == "__main__":
    main()
