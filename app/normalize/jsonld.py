"""JSON-LD VideoObject i daty/dlugosci ISO 8601 ze stron tubow.

Jedna wersja zamiast dziewieciu kopii w scraperach. Kazda funkcja przyjmuje nadzbior
formatow, ktore widzielismy: `PT26M48S`, `P0DT0H41M12S`, `T8M0S`; daty z `Z`, ze strefa
albo z sufiksem `.EDT` (yesporn); JSON-LD jako dict, lista albo `@graph`, VideoObject
takze jako `mainEntity` (pornmike).
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import date, datetime

_JSONLD_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)
_ISO_DUR_RE = re.compile(r"P?(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", re.IGNORECASE)
_TZ_NAME_RE = re.compile(r"\.[A-Z]{2,4}$")
_DATE_PREFIX_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def iso_duration(value: object) -> int | None:
    """Dlugosc ISO 8601 w sekundach; None gdy format nie pasuje albo wychodzi zero
    (zero to zaslepka, nie prawdziwa dlugosc)."""
    if not value:
        return None
    m = _ISO_DUR_RE.match(str(value).strip())
    if not m:
        return None
    d, h, mn, s = (int(g or 0) for g in m.groups())
    return d * 86400 + h * 3600 + mn * 60 + s or None


def iso_date(value: object) -> date | None:
    """Data z `2026-05-20T14:55:13+00:00`, `...Z`, `....EDT` albo samego `YYYY-MM-DD...`."""
    if not value:
        return None
    cleaned = _TZ_NAME_RE.sub("", str(value).strip())
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    m = _DATE_PREFIX_RE.match(cleaned)
    try:
        return date.fromisoformat(m.group(1)) if m else None
    except ValueError:
        return None


def _objects(data: object) -> Iterator[dict]:
    if isinstance(data, dict):
        graph = data.get("@graph")
        if isinstance(graph, list):
            for item in graph:
                yield from _objects(item)
        else:
            yield data
    elif isinstance(data, list):
        for item in data:
            yield from _objects(item)


def video_object(html: str) -> dict | None:
    """Pierwszy VideoObject z blokow JSON-LD strony."""
    for m in _JSONLD_RE.finditer(html):
        raw = m.group(1).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        for obj in _objects(data):
            if obj.get("@type") == "VideoObject":
                return obj
            main = obj.get("mainEntity")
            if isinstance(main, dict) and main.get("@type") == "VideoObject":
                return main
    return None
