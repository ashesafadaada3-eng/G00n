"""porntrex.com, KVS z jawnym get_file (patrz `_kvs.resolve_plain_get_file`).

Token get_file jest zwiazany z sesja, ktora pobrala strone: telefon bez jej ciasteczek
dostawal 410 i spadal na proxy (2026-05-31). Finalny adres CDN (cloudswitches,
expires+md5) jest przenosny, wiec telefon gra go wprost.
"""
from __future__ import annotations

from app.extractors._models import StreamSource
from app.extractors.tubes._kvs import resolve_plain_get_file


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    return resolve_plain_get_file(
        page_url, base_url="https://www.porntrex.com", label="porntrex", timeout=timeout
    )
