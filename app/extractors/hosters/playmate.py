"""playmate.to: HLS z API, bez szyfrowania samego adresu.

Protokol (2026-10-18, zgloszenie 3e05d5df: w apce sam "loading"):
  1. Embed `https://playmate.to/embed/<kod>` to JW Player z zaciemnionym
     `player-core.min.js`.
  2. Player robi `POST /api/s` z JSON-em `{"c": <kod>, "d": <ios|android|desktop>}`
     i dostaje `{"sx": "https://<cdn>/hls/<token>/master.txt", ...}`. Crypto-js i pako
     w skrypcie sluza tylko licznikowi wyswietlen, nie zrodlu.
  3. `master.txt` to zwykly manifest HLS (application/vnd.apple.mpegurl), wariant tez
     `.txt`, segmenty przebrane za .css/.js/.woff, w srodku MPEG-TS.

API zwraca 403 bez naglowkow jak z `fetch` (Sec-Fetch-Mode: cors itd.); curl_cffi z
profilem Chrome domyslnie wysyla naglowki nawigacji. Manifest, wariant i segmenty
dzialaja z innego IP niz to, ktore wolalo API (sprawdzone VPS vs przegladarka), bez
Referera, wiec telefon gra direct; przez VPS idzie tylko manifest (`.txt` zamiast
`.m3u8` wymaga przejscia /proxy/hls, patrz playback._proxify_link).
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urlparse

from app.extractors._fetch import _DEFAULT_IMPERSONATE
from app.extractors._models import HosterDead, StreamSource

log = logging.getLogger(__name__)

_HOST_RE = re.compile(r"^(?:www\.)?playmate\.to$", re.IGNORECASE)
_CODE_RE = re.compile(r"/(?:embed|e|v|d)/([A-Za-z0-9]+)")


def matches(url: str) -> bool:
    try:
        return bool(_HOST_RE.match(urlparse(url).hostname or ""))
    except Exception:
        return False


def extract(embed_url: str, *, timeout: float = 20.0) -> list[StreamSource]:
    m = _CODE_RE.search(urlparse(embed_url).path)
    if not m:
        return []
    from curl_cffi import requests as cf

    code = m.group(1)
    headers = {
        "Referer": f"https://playmate.to/embed/{code}",
        "Origin": "https://playmate.to",
        "Accept": "*/*",
        "Content-Type": "application/json",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Dest": "empty",
    }
    try:
        r = cf.post(
            "https://playmate.to/api/s",
            data=json.dumps({"c": code, "d": "desktop"}),
            headers=headers,
            impersonate=_DEFAULT_IMPERSONATE,
            timeout=timeout,
        )
    except Exception as e:
        log.info("playmate: api failed %s: %s", embed_url, e)
        return []
    if r.status_code == 404:
        raise HosterDead(f"playmate {code}: {r.text[:80]}")
    if r.status_code != 200:
        log.info("playmate: api status=%s for %s: %s", r.status_code, code, r.text[:120])
        return []
    try:
        url = (r.json() or {}).get("sx")
    except ValueError:
        return []
    if not url or not url.startswith("http"):
        return []
    return [StreamSource(link=url, quality=None, type="m3u8")]
