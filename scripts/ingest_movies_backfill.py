"""Pelne zaciagniecie filmow z jednego zrodla (bez delty), np. po przerwie w ingescie.

Codzienny _job_movie_ingest idzie w trybie przyrostowym (dooplay: 3 strony listy), wiec
po kilku tygodniach przestoju zrodla zaleglosci same sie nie nadrobia. Pelny tryb dooplay
czyta do 50 stron; `--pages A-B` (tylko dooplay) bierze dowolny zakres listy, zeby duzy
katalog (pandamovies: 3586 stron, 2026-10-18) puscic w kilku kontenerach naraz.
Uzycie (z pliku, w osobnym kontenerze):
    docker compose run -d --name X worker python3 /srv/scripts/ingest_movies_backfill.py pandamovies [limit]
    docker compose run -d --name X worker python3 /srv/scripts/ingest_movies_backfill.py pandamovies --pages 51-640
"""
import argparse
import logging
import sys

from app.connectors import get_movie_connectors
from app.ingest import ingest_movies_from_connector

logging.basicConfig(level=logging.INFO)
ap = argparse.ArgumentParser()
ap.add_argument("source")
ap.add_argument("limit", nargs="?", type=int, default=None)
ap.add_argument("--pages", default=None, help="A-B, zakres stron listy (dooplay)")
args = ap.parse_args()

connectors = dict(get_movie_connectors())
if args.source not in connectors:
    sys.exit(f"nie ma konektora filmow {args.source!r}, sa: {sorted(connectors)}")
conn = connectors[args.source]()
if args.pages:
    first, last = (int(x) for x in args.pages.split("-"))
    if not hasattr(conn, "_listing_path"):
        sys.exit("--pages dziala tylko dla konektorow dooplay")
    base_path = conn._listing_path
    # fetch_movies liczy strony od 1; przesuwamy je na zakres i ucinamy na jego koncu.
    conn._listing_path = lambda page: base_path(page + first - 1)
    conn._MAX_PAGES_FULL = last - first + 1
print(ingest_movies_from_connector(conn, limit=args.limit, use_delta=False))
