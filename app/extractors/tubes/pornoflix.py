"""pornoflix.com, lustro hqporner (te same tytuly i ten sam hoster mydaddy).

Zrodla pornoflix nie przychodza z ingestu: dopina je `app/scheduler/pornoflix_rescue.py`
do scen, ktorych strona na hqporner zniknela.

Plik siedzi w JSON-LD `contentUrl`, w jednej z dwoch postaci (probka 2026-11-02, po rowno):
- `cdn.veporn.com/<slug>.mp4`: zwykle mp4, gra z kazdego IP, bez Referera,
- embed `mydaddy.cc/video/<hash>/`: adresy bigcdn w nim wiaza sie z IP, ktore pobralo
  embed (z VPS telefon dostaje 404), wiec embed resolwuje telefon
  (mobile/src/lib/pornoflixResolver.ts). Tu oddajemy go jako hoster: gdy resolver na
  telefonie zawiedzie, apka otworzy embed w WebView z Refererem pornoflix.
"""
from __future__ import annotations

import json
import logging
import re

from app.extractors._fetch import fetch_tube_html
from app.extractors._models import StreamSource

log = logging.getLogger(__name__)

_CONTENT_URL_RE = re.compile(r'"contentUrl"\s*:\s*"([^"]+)"')
_VEPORN_RE = re.compile(r"^https?://cdn\.veporn\.com/", re.IGNORECASE)
_EMBED_HOST_RE = re.compile(r"//(?:[a-z0-9-]+\.)?(?:mydaddy|hqwo|flyflv)\.[a-z]{2,4}/", re.IGNORECASE)


def content_url(page_html: str) -> str | None:
    m = _CONTENT_URL_RE.search(page_html)
    return json.loads(f'"{m.group(1)}"') if m else None


def extract(page_url: str, *, timeout: float = 30.0) -> list[StreamSource] | None:
    url = content_url(fetch_tube_html(page_url, timeout=timeout))
    if not url:
        log.warning("pornoflix: brak contentUrl na %s", page_url)
        return None
    if _VEPORN_RE.search(url):
        return [StreamSource(link=url, type="mp4", referer="https://pornoflix.com/")]
    if _EMBED_HOST_RE.search(url):
        return [StreamSource(link=url, type="hoster")]
    log.warning("pornoflix: nieznany host pliku %s na %s", url, page_url)
    return None
