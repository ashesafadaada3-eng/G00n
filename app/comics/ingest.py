"""Import komiksow: najnowsze z list wszystkich stron (zadanie co kilka godzin) i pelny katalog
(scripts/comics_backfill.py). Kazdy komiks w osobnej transakcji: jeden zly wpis nie cofa reszty."""
from __future__ import annotations

import logging
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from app.comics.madara import ComicGone
from app.comics.parsed import ParsedComic
from app.comics.resolver import upsert_comic
from app.comics.sites import SITES, ComicSite
from app.db import session_scope

log = logging.getLogger(__name__)


def _mark_gone(url: str) -> None:
    """Strona komiksu daje 404: znany wpis znika z odczytu (dead_at), wiersz zostaje."""
    from datetime import UTC, datetime

    from sqlalchemy import update

    from app.models.comic import ComicSource

    with session_scope() as db:
        db.execute(
            update(ComicSource)
            .where(ComicSource.url == url, ComicSource.dead_at.is_(None))
            .values(dead_at=datetime.now(UTC), dead_reason="404")
        )


def ingest_urls(site: ComicSite, urls: list[str], *, workers: int = 3) -> Counter:
    """Strony komiksow pobieramy rownolegle, zapis idzie po kolei (jeden watek bazy).
    Kilka czesci jednej serii (multporn) daje ten sam komiks, zapisujemy go raz."""
    stats: Counter = Counter()
    saved: set[str] = set()

    def fetch_only(url: str):
        try:
            return url, site.fetch_comic(url), None
        except ComicGone:
            return url, None, "gone"
        except Exception as e:  # noqa: BLE001
            return url, None, f"error: {e}"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for url, pc, err in pool.map(fetch_only, urls):
            if err == "gone":
                stats["gone"] += 1
                _mark_gone(url)
                continue
            if err:
                log.info("comics: %s %s", url, err[:200])
                stats["error"] += 1
                continue
            save_comic(pc, stats, saved)
    return stats


def save_comic(pc: ParsedComic, stats: Counter, saved: set[str]) -> None:
    """Zapis jednego komiksu w osobnej transakcji, z licznikiem wyniku."""
    if not pc.title or not pc.chapters:
        stats["empty"] += 1
        return
    if pc.url in saved:
        stats["same_series"] += 1
        return
    saved.add(pc.url)
    try:
        with session_scope() as db:
            _comic, outcome = upsert_comic(db, pc)
        stats[outcome] += 1
    except Exception as e:  # noqa: BLE001
        log.warning("comics: zapis %s: %s", pc.url, e)
        stats["write_error"] += 1


def listing_urls(site: ComicSite, pages: range) -> list[str]:
    urls: list[str] = []
    for page in pages:
        try:
            found = site.listing_urls(page)
        except Exception as e:  # noqa: BLE001
            log.info("comics: lista %s strona %d: %s", site.origin, page, e)
            continue
        if not found:
            break
        urls += [u for u in found if u not in urls]
        time.sleep(0.3)
    return urls


def ingest_latest(max_pages: int = 3) -> dict[str, Counter]:
    """Najnowsze (z nowymi rozdzialami na gorze) z kazdej strony."""
    out: dict[str, Counter] = {}
    for site in SITES.values():
        urls = listing_urls(site, range(1, max_pages + 1))
        out[site.origin] = ingest_urls(site, urls)
        log.info("comics ingest %s: %d adresow %s", site.origin, len(urls), dict(out[site.origin]))
    # Zapas na wypadek, gdyby serwis dopisal gatunek o nieletnich do znanego komiksu.
    from app.comics.resolver import purge_minor_comics

    with session_scope() as db:
        n = purge_minor_comics(db)
    if n:
        log.info("comics ingest: usuniete komiksy z nieletnimi: %d", n)
    return out
