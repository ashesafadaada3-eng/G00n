"""Jednorazowe nadrobienie zaleglosci jednego browse-scrapera (wiecej stron niz w cyklu).

Po co: gdy tub byl przez jakis czas nieosiagalny (porndoe: 10 dni HTTP 403 na IP
serwerowni, 2026-08-21..31), regularny cykl browse-latest bierze tylko 5 stron i nie
dosiegnie tego, co sie nazbieralo. Ten skrypt robi jeden przebieg na N stron dla
JEDNEGO sitetagu, tym samym kodem co scheduler (`app.ingest.ingest_scenes`), wiec wynik
laduje w tych samych tabelach i liczy sie tak samo.

PULAPKA, przez ktora ten plik powstal: `docker compose run -d ... python3 -u -` ze
skryptem podanym przez heredoc na stdin NIE DZIALA. Przy `-d` stdin nie jest domkniety,
wiec python czeka na wejscie w nieskonczonosc: kontener "Up 2 days", zero logu, zero
zapisow, a z zewnatrz wyglada jak dlugie zadanie. Odpalaj skrypty z pliku, po sciezce.

Uzycie (osobny kontener, restart workera go nie ubija):
    docker compose run -d --rm --name goon-catchup-porndoe worker \
        python3 -u /srv/scripts/browse_catchup.py --sitetag porndoecom --pages 14
"""
from __future__ import annotations

import argparse
import logging
import sys
import time

from app.connectors.base import SourceKind
from app.connectors.direct_scrapers import ALL_BROWSE_SCRAPERS
from app.connectors.direct_scrapers._browse_base import ListingUnavailable
from app.ingest import ingest_scenes
from app.scheduler.browse_latest import SCRAPER_SOURCE_NAME

log = logging.getLogger("browse-catchup")


def _pages(scraper, start: int, end: int, pause: float):
    """Strony od `start` z pauza miedzy nimi. Koniec na pustej albo niedostepnej stronie:
    rule34video po ok. 150 stronach w 30 min oddawalo 403 na strony filmow i przebieg
    stawal (11.11.2026), wiec log podaje, od ktorej strony wznowic."""
    for page in range(start, end + 1):
        try:
            scenes = scraper.crawl_page(page)
        except ListingUnavailable as e:
            if e.skipped_only:  # same celowo pominiete (np. za krotkie), listing zyje
                continue
            log.warning("strona %d: %s, koniec (wznow: --start %d)", page, e, page)
            return
        if not scenes:
            log.warning("strona %d pusta albo zablokowana, koniec (wznow: --start %d)", page, page)
            return
        yield from scenes
        if page % 25 == 0:
            log.info("catchup: strona %d z %d", page, end)
        time.sleep(pause)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--sitetag", required=True, help="np. porndoecom")
    p.add_argument("--pages", type=int, default=10)
    p.add_argument("--start", type=int, default=1, help="strona startowa (wznowienie)")
    p.add_argument("--pause", type=float, default=0.0, help="sekundy przerwy miedzy stronami")
    a = p.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    for noisy in ("httpx", "httpcore", "urllib3", "curl_cffi"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    klasa = next((c for c in ALL_BROWSE_SCRAPERS if c.sitetag == a.sitetag), None)
    if klasa is None:
        log.error("nie ma browse-scrapera o sitetag=%s", a.sitetag)
        return 2
    scraper = klasa()
    log.info("catchup %s: %d stron", a.sitetag, a.pages)
    c = ingest_scenes(
        source_kind=SourceKind.scraper,
        source_name=SCRAPER_SOURCE_NAME,
        label=f"browse-catchup:{a.sitetag}",
        items=(
            (lambda: scraper.latest_scenes(max_pages=a.pages))
            if a.start == 1 and not a.pause
            else (lambda: _pages(scraper, a.start, a.pages, a.pause))
        ),
    )
    log.info("KONIEC catchup %s: %s", a.sitetag, c)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
