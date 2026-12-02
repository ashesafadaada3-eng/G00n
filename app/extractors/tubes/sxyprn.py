"""sxyprn.com, direct stream extractor.

Page → `data-vnfo` JSON → URL transform algorytmem boo/ssut51/preda → .vid mp4.

Sxyprn URL'e w `data-vnfo` mają format `/cdn/c8/<seg3>/<seg4>/<ts>/<seg6>/<seg7>.vid`
który wymaga rebuildu zanim CDN zaserwuje video bytes (bez tego endpoint zwraca tylko
pojedynczy timestamp 10B jako placeholder/probe response). Algorytm z `main2.js`:

    tmp[1] += "8/" + base64url("<ssut51(tmp[6])>-sxyprn.com-<ssut51(tmp[7])>")
    tmp[5] -= ssut51(tmp[6]) + ssut51(tmp[7])    # preda

gdzie ssut51 sumuje cyfry w stringu. Po tym joinujemy → finalny URL serwujący mp4.

Każdy fetch strony zwraca FRESH signed URL (różne tokeny i timestamp).
"""
from __future__ import annotations

import base64
import json
import logging
import re

from app.extractors._fetch import fetch_tube_html
from app.extractors._models import HosterDead, StreamSource

log = logging.getLogger(__name__)


_VNFO_RE = re.compile(r"data-vnfo='([^']+)'")
# Skasowany post: tytul strony zaczyna sie od "Post Not Found", a komunikat stoi w miejscu
# posta. Sam napis bywa tez w opisie, komentarzu albo kafelku z listy obok (przeglad kodu
# 2.11.2026).
_NOT_FOUND_RE = re.compile(
    r"<title>\s*Post Not Found\b|<span class=[\"']page_message[\"']>\s*Post Not Found\s*<",
    re.IGNORECASE,
)


def _ssut51(s: str) -> int:
    """Sumuje wszystkie cyfry w stringu."""
    return sum(int(c) for c in s if c.isdigit())


def _boo(ss: int, es: int) -> str:
    """base64url-safe `<ss>-sxyprn.com-<es>` z `=`→`.`."""
    raw = f"{ss}-sxyprn.com-{es}".encode()
    return (
        base64.b64encode(raw)
        .decode()
        .replace("+", "-")
        .replace("/", "_")
        .replace("=", ".")
    )


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    html = fetch_tube_html(page_url, timeout=timeout)
    m = _VNFO_RE.search(html)
    try:
        vnfo = json.loads(m.group(1)) if m else None
    except json.JSONDecodeError:
        log.warning("sxyprn: bad vnfo JSON in %s", page_url)
        return None
    if not isinstance(vnfo, dict) or not vnfo:
        # sxyprn soft-404: usunięty post zwraca HTTP 200 ze stroną "Post Not Found"
        # (nie 404), więc bez tego extractor zwracał None → resolve traktował jako
        # transient i NIGDY nie oznaczał źródła dead (bug-report 2026-06-07, scena
        # 75aa3316). Sprawdzamy dopiero przy braku danych playera (martwa strona ma
        # `data-vnfo='[]'`) i tylko w tytule albo komunikacie strony.
        if _NOT_FOUND_RE.search(html):
            raise HosterDead(f"sxyprn {page_url}: post deleted (Post Not Found)")
        if not m:
            log.warning("sxyprn: no data-vnfo in %s", page_url)
        return None

    sources: list[StreamSource] = []
    for _pid, src in vnfo.items():
        if not isinstance(src, str) or not src.startswith("/cdn/"):
            continue
        tmp = src.split("/")
        if len(tmp) < 8:
            log.warning("sxyprn: short path (%d segs) %s", len(tmp), src)
            continue
        try:
            s6 = _ssut51(tmp[6])
            s7 = _ssut51(tmp[7])
            tmp[1] += "8/" + _boo(s6, s7)
            tmp[5] = str(int(tmp[5]) - s6 - s7)
        except (ValueError, IndexError) as e:
            log.warning("sxyprn: transform failed for %s: %s", src, e)
            continue
        sources.append(StreamSource(link="https://sxyprn.com" + "/".join(tmp), type="mp4"))

    return sources or None
