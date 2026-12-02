"""watchporn.to, KVS z jawnym get_file (patrz `_kvs.resolve_plain_get_file`).

Ten sam wzorzec co porntrex. Token nie jest zwiazany z IP (206 z VPS, 2026-07-02),
wiec telefon gra finalny adres wprost.
"""
from __future__ import annotations

from app.extractors._models import StreamSource
from app.extractors.tubes._kvs import resolve_plain_get_file


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    return resolve_plain_get_file(
        page_url, base_url="https://watchporn.to", label="watchporn", timeout=timeout
    )
