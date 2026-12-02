"""Per-device self-service: kopia stanu (ulubione, progres, blacklisty) z innego
urządzenia po jego kodzie transferu. Dawne przejmowanie wierszy `legacy-shared` sprzed
migracji 0022 usunięte 2026-10-23, gdy na prodzie nie zostało już nic do przejęcia.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.device import LEGACY_DEVICE, get_device_id
from app.auth import require_api_key
from app.db import get_session

router = APIRouter(prefix="/me", tags=["me"], dependencies=[Depends(require_api_key)])

# (tabela, kolumna-encji), wszystkie tabele device-scoped (migracja 0022).
_TABLES: list[tuple[str, str]] = [
    ("favorite_performers", "performer_id"),
    ("favorite_studios", "studio_id"),
    ("favorite_scenes", "scene_id"),
    ("favorite_movies", "movie_id"),
    ("scene_play_progress", "scene_id"),
    ("movie_play_progress", "movie_id"),
    ("watch_later_scenes", "scene_id"),
    ("watch_later_movies", "movie_id"),
    ("blacklisted_performers", "performer_id"),
    ("blacklisted_studios", "studio_id"),
    ("blacklisted_tags", "tag_id"),
    # Feed Swipe: widziane klipy i ulubione klipy jadą z użytkownikiem na nowy telefon.
    # Afiniczność (clip_affinity) celowo NIE: ma jeden wiersz na urządzenie bez kolumny
    # encji, a i tak odbuduje się z pierwszych zdarzeń.
    ("clip_seen", "clip_id"),
    ("clip_favorites", "clip_id"),
]


class ImportOut(BaseModel):
    device_id: str
    imported: dict[str, int]


# Tabele do przeniesienia przy transferze między urządzeniami + kolumna-encji do dedupu.
# saved_searches ma własne `id` PK (nie (device_id,encja)), więc dedup po `query`.
_COPY_TABLES: list[tuple[str, str]] = _TABLES + [
    ("saved_searches", "query"),
    ("clip_blacklist", "value"),
    # Przypiete i ukryte strony (bez FK, kluczem jest napis origin). favorite_sites
    # brakowalo tu od poczatku, wiec przypiecia nie przechodzily kodem synchronizacji.
    ("favorite_sites", "origin"),
    ("hidden_sites", "origin"),
    # Gotowe filtry tresci (przelacznik "Hide gay, bi and trans scenes", 18.11.2026).
    ("content_filters", "name"),
]


@router.post("/import/{source_device}", response_model=ImportOut)
def import_from_device(
    source_device: str,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> ImportOut:
    """Backup/transfer stanu (ulubione/blacklisty/progres/zapisane wyszukiwania) z innego
    urządzenia na wołające. `source_device` to device_id starego telefonu (pełni rolę kodu
    transferu, jest losowym UUID, więc jego znajomość == autoryzacja; instancja bez kont).

    KOPIUJE (nie przenosi): stary telefon zachowuje swoje. Dedup: pomija encje które
    urządzenie już ma. Idempotentne. `id`-PK (saved_searches) dostaje nowy gen_random_uuid()."""
    imported: dict[str, int] = {}
    source = (source_device or "").strip()[:64]
    if not source or source == device_id or source == LEGACY_DEVICE:
        return ImportOut(device_id=device_id, imported={})
    for table, dedup_col in _COPY_TABLES:
        cols = [
            r[0]
            for r in session.execute(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_name = :t ORDER BY ordinal_position"
                ).bindparams(t=table)
            ).all()
        ]
        if not cols:
            continue
        select_exprs = ", ".join(
            ":dev" if c == "device_id" else ("gen_random_uuid()" if c == "id" else f"src.{c}")
            for c in cols
        )
        sql = (
            f"INSERT INTO {table} ({', '.join(cols)}) "
            f"SELECT {select_exprs} FROM {table} src "
            f"WHERE src.device_id = :src AND NOT EXISTS ("
            f"  SELECT 1 FROM {table} t WHERE t.device_id = :dev AND t.{dedup_col} = src.{dedup_col})"
            # Dwa importy naraz (podwojne tapniecie) widzialy brak tych samych wierszy i drugi
            # wywracal sie na kluczu, cofajac caly import (przeglad kodu 2.11.2026).
            " ON CONFLICT DO NOTHING"
        )
        res = session.execute(text(sql).bindparams(dev=device_id, src=source))
        imported[table] = res.rowcount or 0
    session.commit()
    return ImportOut(device_id=device_id, imported=imported)


