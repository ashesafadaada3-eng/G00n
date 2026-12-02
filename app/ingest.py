"""Orchestracja per-source ingest.

Cykl:
 1. Otwórz IngestRun (status=running).
 2. Iteruj `connector.fetch_scenes(since=last_successful_run-buffer, limit=limit)`.
 3. Dla każdej RawScene:
    - hash = sha256(canonical_json(raw))
    - upsert do `external_records`: jeśli (source, kind, external_id) istnieje i hash niezmieniony → tylko `last_seen_at`. Inaczej → zapis i przekaż dalej.
    - normalize_scene → resolve_scene (commit incrementally? na razie commit per-record).
 4. Zamknij IngestRun (records_seen / new / updated / errors).

Idempotencja:
 - external_records ma UNIQUE(source_id, entity_kind, external_id), INSERT … ON CONFLICT DO UPDATE.
 - resolver dla istniejącego SceneExternalRef tylko aktualizuje pola.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.config import get_settings
from app.connectors.base import BaseConnector, BaseMovieConnector, RawMovie, RawScene
from app.db import session_scope
from app.models.external_record import EntityKind, ExternalRecord
from app.models.ingest_run import IngestRun, IngestStatus
from app.models.source import Source, SourceKind
from app.normalize.movies import normalize_movie
from app.normalize.scenes import NormalizedScene, normalize_scene
from app.resolve.gates import TRAILER_8MIN_ORIGINS, is_minor_tag, is_too_short, is_trailer_8min
from app.resolve.movie_resolver import resolve_movie
from app.resolve.scene_resolver import resolve_scene

log = logging.getLogger(__name__)


# Clip-store studia (ManyVids/IWantClips/Clips4Sale/...), content twórców z paywalla.
# Darmowe tube'y go nie hostują, więc z canonical (TPDB/StashDB) wjeżdża jako permanentny
# orphan (56% ingestu canonical, ~860/dzień, ~550k w DB). Skipujemy resolve dla tych scen
# gdy źródło jest canonical, oszczędza ~połowę resolve-time i nie zaśmieca katalogu.
# NIE skipujemy dla tube'ów: tube scena z clip-store studiem MA playback, więc jest grywalna.
_CLIP_STORE_RE = re.compile(
    r"^\s*(manyvids|i ?want ?clips|clips4sale|fancentro|loyalfans|onlyfans|fansly|modelhub)\b",
    re.IGNORECASE,
)


def is_clip_store_studio(name: str | None) -> bool:
    return bool(name) and _CLIP_STORE_RE.match(name) is not None


def _skip_clip_store_canonical(session: Session, *, source_id: uuid.UUID, studio_name: str | None) -> bool:
    """True gdy scena to clip-store content z canonical source → pomijamy resolve."""
    if not get_settings().skip_clip_store:
        return False
    if not is_clip_store_studio(studio_name):
        return False
    src = session.get(Source, source_id)
    return src is not None and src.kind in (SourceKind.tpdb, SourceKind.stashdb)


def _skip_short_tube_scene(session: Session, *, source_id: uuid.UUID, norm: NormalizedScene) -> bool:
    """True gdy scena ze scrapera/tube ma ZNANY duration < `min_ingest_duration_sec`
    (trailer/teaser/preview, śmieć). Nieznany duration → NIE wycinamy (mogłaby być pełna
    scena bez metadanych). Tylko scraper-source, canonical (TPDB/StashDB) zostawiamy.
    porndoe/deep-crawl ciągną z głębi katalogu sporo trailerów <3min (2026-06-03)."""
    dur = norm.duration_sec
    if dur is None:
        ps_durs = [ps.duration_sec for ps in norm.playback_sources if ps.duration_sec]
        dur = max(ps_durs) if ps_durs else None
    # Prog per serwis (gates.ORIGIN_MIN_DURATION_SEC); scraper daje jedno zrodlo.
    origins = {ps.origin for ps in norm.playback_sources}
    if not is_too_short(dur, next(iter(origins)) if len(origins) == 1 else None):
        return False
    src = session.get(Source, source_id)
    return src is not None and src.kind == SourceKind.scraper


# Lista tubow i zakres 7:58-8:02 sa w app/resolve/gates.py, wspolne z kolejka dlugosci i
# enrich-duration (tam bramka dziala na dlugosc dopisana po imporcie).
_TRAILER_8MIN_ORIGINS = TRAILER_8MIN_ORIGINS


def _skip_tube_trailer_8min(norm: NormalizedScene) -> bool:
    """True gdy scena z tuba z listy w gates.py trwa 7:58-8:02 (skrot studia, nie pelna scena)."""
    return any(is_trailer_8min(ps.duration_sec or norm.duration_sec, ps.origin) for ps in norm.playback_sources)


def _canonical_json(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()


def _hash_raw(payload: dict) -> bytes:
    return hashlib.sha256(_canonical_json(payload)).digest()


def _has_nul(obj) -> bool:
    """Szybki rekurencyjny check na NUL byte (U+0000) w stringach. Short-circuituje,
    więc dla czystych rekordów (99.99%) zero narzutu poza tanim spacerem."""
    if isinstance(obj, str):
        return "\x00" in obj
    if isinstance(obj, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in obj.items())
    if isinstance(obj, list):
        return any(_has_nul(v) for v in obj)
    return False


def _strip_nul(obj):
    """Rekurencyjnie usuwa NUL byte (U+0000) ze stringów (wartości i klucze dict).

    Postgres JSONB/text NIE umie przechowywać `\\u0000` (DataError UntranslatableCharacter,
    GOON-Z 2026-06-11: TPDB podał alias performera "Ramon\\u0000..."). Strip przed hash +
    insert ORAZ przed normalize (aliasy → kolumny TEXT), żeby cała scena/film weszły do
    ingestu zamiast się wywalić."""
    if isinstance(obj, str):
        return obj.replace("\x00", "") if "\x00" in obj else obj
    if isinstance(obj, dict):
        return {_strip_nul(k): _strip_nul(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_strip_nul(v) for v in obj]
    return obj


def get_or_create_source(
    session: Session, *, kind: SourceKind, name: str, base_url: str | None = None
) -> Source:
    src = session.execute(select(Source).where(Source.name == name)).scalar_one_or_none()
    if src is not None:
        return src
    src = Source(kind=kind, name=name, base_url=base_url)
    session.add(src)
    session.flush()
    return src


def _last_successful_started_at(
    session: Session, source_id: uuid.UUID, label: str
) -> datetime | None:
    # Poczatek, nie koniec przebiegu: rekord zmieniony w trakcie trafia na gore listy, ktora
    # przebieg juz przeczytal, wiec lapie go dopiero nastepny. Od konca przebieg dluzszy niz
    # bufor delty (1 h) zostawial luke: stashdb 8.11 i 13.11 szedl 72-75 min, zmiany
    # z pierwszych ~15 min nie weszly nigdzie.
    # Po etykiecie, nie po samym zrodle: przebiegi performer-driven:tpdb:<osoba> konczyly sie
    # sukcesem co 12 h pod tym samym zrodlem i przesuwaly start delty glownego importu, wiec
    # po nieudanym glownym przebiegu sceny z luki przepadaly (przeglad kodu 2.11.2026).
    # "partial" z kilkoma bledami tez sie liczy. Inaczej jeden rekord, ktory zawsze pada
    # (np. pole za dlugie dla kolumny), blokowal start delty na zawsze i okno roslo, az
    # przebieg nie miescil sie w limicie czasu (przeglad kodu 2.11.2026). Taki rekord i tak
    # padlby znowu; przy wiekszej liczbie bledow (awaria) start stoi jak dotad.
    err_count = func.coalesce(IngestRun.errors["count"].as_integer(), 1_000_000)
    few_errors = and_(
        IngestRun.status == IngestStatus.partial,
        err_count <= func.greatest(3, IngestRun.records_seen / 100),
    )
    return session.execute(
        select(IngestRun.started_at)
        .where(
            IngestRun.source_id == source_id,
            IngestRun.label == label,
            or_(IngestRun.status == IngestStatus.success, few_errors),
            IngestRun.finished_at.is_not(None),
        )
        .order_by(IngestRun.finished_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def _upsert_external_record(
    session: Session,
    *,
    source_id: uuid.UUID,
    entity_kind: EntityKind,
    external_id: str,
    raw_hash: bytes,
    now: datetime,
) -> tuple[bool, bool]:
    """Returns (is_new, hash_changed)."""
    existing = session.execute(
        select(ExternalRecord.raw_hash).where(
            ExternalRecord.source_id == source_id,
            ExternalRecord.entity_kind == entity_kind,
            ExternalRecord.external_id == external_id,
        )
    ).scalar_one_or_none()

    is_new = existing is None
    hash_changed = is_new or bytes(existing) != raw_hash

    stmt = (
        pg_insert(ExternalRecord)
        .values(
            source_id=source_id,
            entity_kind=entity_kind,
            external_id=external_id,
            raw_hash=raw_hash,
            fetched_at=now,
            last_seen_at=now,
        )
        .on_conflict_do_update(
            index_elements=["source_id", "entity_kind", "external_id"],
            set_={
                "raw_hash": raw_hash,
                "fetched_at": now,
                "last_seen_at": now,
            }
            if hash_changed
            else {"last_seen_at": now},
        )
    )
    session.execute(stmt)
    return is_new, hash_changed


def run_ingest(
    *,
    source_kind: SourceKind,
    source_name: str,
    label: str,
    fetch: Callable[[datetime | None], Iterable[Any]],
    process: Callable[[uuid.UUID, Any, dict[str, int]], None],
    delta_buffer: timedelta | None = None,
    run_info: Callable[[], dict] | None = None,
) -> dict[str, int]:
    """Jeden przebieg importu: wiersz ingest_runs, petla po rekordach, zamkniecie ze statusem.

    `fetch(since)` daje rekordy; `since` to poczatek ostatniego udanego przebiegu zrodla minus
    `delta_buffer` (None = bez delty, pelny przebieg). `process(source_id, rekord, liczniki)`
    zapisuje jeden rekord. Po 50 bledach przebieg sie przerywa i konczy jako failed.
    `run_info()` po petli: dodatkowe pola do ingest_runs.errors, tez przy sukcesie (np. ile
    pozycji scraper pominal celowo, patrz watchdog listingu).
    Wspolne dla importu ze zrodel, filmow, listingow serwisow i wyszukiwania po performerze;
    wczesniej kazde z nich mialo wlasna kopie tej petli.
    """
    counters = {"seen": 0, "new": 0, "updated": 0, "skipped": 0, "errors": 0}

    with session_scope() as session:
        source = get_or_create_source(session, kind=source_kind, name=source_name)
        since: datetime | None = None
        if delta_buffer is not None:
            last = _last_successful_started_at(session, source.id, label[:200])
            if last is not None:
                since = last - delta_buffer
        run = IngestRun(source_id=source.id, status=IngestStatus.running, label=label[:200])
        session.add(run)
        session.flush()
        run_id = run.id
        source_id = source.id

    log.info(
        "ingest start label=%s since=%s run_id=%s",
        label,
        since.isoformat() if since else "FULL",
        run_id,
    )

    failed = False
    error_payload: dict | None = None

    try:
        for raw in fetch(since):
            counters["seen"] += 1
            try:
                process(source_id, raw, counters)
            except Exception as exc:  # pragma: no cover - obronnie
                counters["errors"] += 1
                log.exception("ingest %s: rekord %s padl: %s", label, getattr(raw, "external_id", "?"), exc)
                if counters["errors"] > 50:
                    error_payload = {"message": "too many errors, aborting", "count": counters["errors"]}
                    raise
    except Exception as exc:
        failed = True
        if error_payload is None:
            error_payload = {"message": str(exc), "type": type(exc).__name__}
        if type(exc).__name__ == "ListingUnavailable":
            # Pojedyncza blokada listingu to nie blad kodu i nie powod do zdarzenia w Sentry
            # (GOON-B0, GOON-B3). Serie zglasza watchdog listingu z ingest_runs.
            log.warning("ingest %s: listing niedostepny: %s", label, exc)
        else:
            log.exception("ingest %s: przebieg padl: %s", label, exc)
    info = run_info() if run_info is not None else None

    with session_scope() as session:
        run = session.get(IngestRun, run_id)
        assert run is not None
        run.finished_at = datetime.now(UTC)
        if failed:
            run.status = IngestStatus.failed
        elif counters["errors"] > 0:
            run.status = IngestStatus.partial
            if error_payload is None:
                error_payload = {"count": counters["errors"]}
        else:
            run.status = IngestStatus.success
        run.records_seen = counters["seen"]
        run.records_new = counters["new"]
        run.records_updated = counters["updated"]
        if error_payload is not None or info:
            run.errors = {**(error_payload or {}), **(info or {})}

    log.info("ingest done label=%s counters=%s", label, counters)
    return counters


def ingest_from_connector(
    connector: BaseConnector,
    *,
    limit: int | None = None,
    use_delta: bool = True,
    delta_buffer: timedelta = timedelta(hours=1),
) -> dict[str, int]:
    """Jeden cykl importu scen z connectora (TPDB, StashDB). Zwraca liczniki."""
    return run_ingest(
        source_kind=connector.kind,
        source_name=connector.name,
        label=connector.name,
        fetch=lambda since: connector.fetch_scenes(since=since, limit=limit),
        process=lambda sid, raw, c: _process_scene(source_id=sid, raw_scene=raw, counters=c),
        delta_buffer=delta_buffer if use_delta else None,
    )


def ingest_scenes(
    *,
    source_kind: SourceKind,
    source_name: str,
    label: str,
    items: Callable[[], Iterable[RawScene]],
    backfill: bool = False,
    run_info: Callable[[], dict] | None = None,
) -> dict[str, int]:
    """Import scen z dowolnego iteratora (listing serwisu, wyszukiwanie po performerze).

    backfill=True: sceny to dociaganie starego katalogu (wyszukiwanie po nazwie zwraca cala
    kariere performera, glownie stare sceny z falszywa data tuba), wiec nie licza sie jako
    nowe. TPDB/StashDB zostawiaja False.
    """
    return run_ingest(
        source_kind=source_kind,
        source_name=source_name,
        label=label,
        fetch=lambda _since: items(),
        process=lambda sid, raw, c: _process_scene(
            source_id=sid, raw_scene=raw, counters=c, backfill=backfill
        ),
        run_info=run_info,
    )

def _process_scene(
    *,
    source_id: uuid.UUID,
    raw_scene: RawScene,
    counters: dict[str, int],
    backfill: bool = False,
) -> None:
    payload = raw_scene.raw or raw_scene.model_dump(mode="json")
    if _has_nul(payload):
        # Strip NUL ze structured fields (→ normalize_scene → kolumny TEXT performera/
        # aliasów), inaczej insert pada na UntranslatableCharacter i scena nigdy nie wchodzi
        # (GOON-Z). Payload czyścimy dalej, bo z niego jest raw_hash: inna wartość
        # przemieliłaby od nowa wszystkie rekordy z NUL.
        payload = _strip_nul(payload)
        raw_scene = raw_scene.model_validate(_strip_nul(raw_scene.model_dump()))
    raw_hash = _hash_raw(payload)
    now = datetime.now(UTC)

    with session_scope() as session:
        is_new, hash_changed = _upsert_external_record(
            session,
            source_id=source_id,
            entity_kind=EntityKind.scene,
            external_id=raw_scene.external_id,
            raw_hash=raw_hash,
            now=now,
        )
        if not hash_changed:
            counters["skipped"] += 1
            return

        norm = normalize_scene(raw_scene)
        studio_name = norm.studio.name if norm.studio else None
        if (
            _skip_clip_store_canonical(session, source_id=source_id, studio_name=studio_name)
            or _skip_short_tube_scene(session, source_id=source_id, norm=norm)
            or _skip_tube_trailer_8min(norm)
            or any(is_minor_tag(t.slug) for t in norm.tags)
        ):
            counters["skipped"] += 1
            return

        result = resolve_scene(session, norm=norm, source_id=source_id, backfill=backfill)

        if result.was_created:
            counters["new"] += 1
        else:
            counters["updated"] += 1
        log.debug(
            "scene resolved external=%s path=%s scene_id=%s score=%s",
            raw_scene.external_id,
            result.path,
            result.scene.id,
            result.score,
        )


def ingest_movies_from_connector(
    connector: BaseMovieConnector,
    *,
    limit: int | None = None,
    use_delta: bool = True,
    delta_buffer: timedelta = timedelta(hours=1),
) -> dict[str, int]:
    """Import filmow (paradisehill, dooplay, wp_movies...): ta sama petla co sceny, z
    `RawMovie` przez `_process_movie`. Przebiegi w tej samej tabeli `ingest_runs`."""
    return run_ingest(
        source_kind=connector.kind,
        source_name=connector.name,
        label=f"movies:{connector.name}",
        fetch=lambda since: connector.fetch_movies(since=since, limit=limit),
        process=lambda sid, raw, c: _process_movie(source_id=sid, raw_movie=raw, counters=c),
        delta_buffer=delta_buffer if use_delta else None,
    )

def _process_movie(*, source_id: uuid.UUID, raw_movie: RawMovie, counters: dict[str, int]) -> None:
    payload = raw_movie.raw or raw_movie.model_dump(mode="json")
    if _has_nul(payload):
        payload = _strip_nul(payload)
        raw_movie = raw_movie.model_validate(_strip_nul(raw_movie.model_dump()))
    raw_hash = _hash_raw(payload)
    now = datetime.now(UTC)

    with session_scope() as session:
        is_new, hash_changed = _upsert_external_record(
            session,
            source_id=source_id,
            entity_kind=EntityKind.movie,
            external_id=raw_movie.external_id,
            raw_hash=raw_hash,
            now=now,
        )
        if not hash_changed:
            counters["skipped"] += 1
            return

        norm = normalize_movie(raw_movie)
        result = resolve_movie(session, norm=norm, source_id=source_id)

        if result.was_created:
            counters["new"] += 1
        else:
            counters["updated"] += 1
        log.debug(
            "movie resolved external=%s path=%s movie_id=%s",
            raw_movie.external_id,
            result.path,
            result.movie.id,
        )
