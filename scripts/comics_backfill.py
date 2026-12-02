"""Pelny katalog komiksow z listy najnowszych (26.11.2026).

    python3 scripts/comics_backfill.py --site allporncomic --pages 1-470 [--workers 3]
    python3 scripts/comics_backfill.py --site novelcrow --pages 1-660
    python3 scripts/comics_backfill.py --site multporn --pages 1-467
    python3 scripts/comics_backfill.py --site xyzcomics --pages 1-272   # po 100 wpisow

Lista po kilka stron naraz, potem strony komiksow. Przerwany przebieg mozna puscic od strony,
na ktorej stanal (log co 10 stron); znane wpisy tylko sie odswieza.
"""
from __future__ import annotations

import argparse
import logging
from collections import Counter

from app.comics.ingest import ingest_urls, listing_urls, save_comic
from app.comics.sites import SITES

log = logging.getLogger("comics_backfill")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", choices=sorted(SITES), required=True)
    ap.add_argument("--pages", default="1-10")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--chunk", type=int, default=10)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    site = SITES[a.site]
    start, end = (int(x) for x in a.pages.split("-"))
    total: Counter = Counter()
    if hasattr(site, "iter_catalog"):
        # xyzcomics: serie skladamy z calego katalogu naraz (czesci sa rozrzucone po liscie).
        saved: set[str] = set()
        for i, pc in enumerate(site.iter_catalog(range(start, end + 1)), 1):
            save_comic(pc, total, saved)
            if i % 200 == 0:
                log.info("zapisane %d komiksow: %s", i, dict(total))
        log.info("koniec %s", dict(total))
        return
    for chunk_start in range(start, end + 1, a.chunk):
        pages = range(chunk_start, min(chunk_start + a.chunk, end + 1))
        urls = listing_urls(site, pages)
        if not urls:
            log.info("strony %d-%d puste, koniec", pages.start, pages.stop - 1)
            break
        stats = ingest_urls(site, urls, workers=a.workers)
        total.update(stats)
        log.info("strony %d-%d: %d adresow %s | razem %s", pages.start, pages.stop - 1, len(urls),
                 dict(stats), dict(total))
    log.info("koniec %s", dict(total))


if __name__ == "__main__":
    main()
