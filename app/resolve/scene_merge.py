"""Scalanie dwóch scen kanonicznych w jedną (admin merge).

`keep_id` przejmuje wszystko od `drop_id`:
  - external_refs (ze zmianą scene_id na keep)
  - scene_performers (z deduplikacją na (scene_id, performer_id))
  - scene_tags
  - scene_fingerprints
Następnie `drop` Scene jest usuwana, CASCADE i tak by wyczyściło reszta, ale
relacje i tak przepinamy do `keep`, a nie kasujemy razem ze sceną.

Pending merge_candidates referencjonujące `drop_id` (left lub right) są przepinane na
`keep_id`, patrz `_repoint_pending_candidates`.
"""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import and_, or_, select, text, update
from sqlalchemy.orm import Session

from app.models.merge_candidate import MergeCandidate, MergeKind, MergeStatus
from app.models.playback_source import PlaybackSource
from app.models.scene import (
    Scene,
    SceneExternalRef,
    SceneFingerprint,
    ScenePerformer,
    SceneTag,
)
from app.models.source import Source, SourceKind

log = logging.getLogger(__name__)


def _is_canonical(session: Session, source_id: uuid.UUID | None) -> bool:
    if source_id is None:
        return False
    src = session.get(Source, source_id)
    return src is not None and src.kind in (SourceKind.tpdb, SourceKind.stashdb)


def _has_canonical_ref(session: Session, scene_id: uuid.UUID) -> bool:
    return session.execute(
        select(SceneExternalRef.scene_id)
        .join(Source, Source.id == SceneExternalRef.source_id)
        .where(
            SceneExternalRef.scene_id == scene_id,
            Source.kind.in_((SourceKind.tpdb, SourceKind.stashdb)),
        )
        .limit(1)
    ).first() is not None


class MergeError(Exception):
    pass


def merge_scenes(
    session: Session,
    *,
    keep_id: uuid.UUID,
    drop_id: uuid.UUID,
    resolved_by: str | None = None,
) -> Scene:
    if keep_id == drop_id:
        raise MergeError("cannot merge scene into itself")

    keep = session.get(Scene, keep_id)
    drop = session.get(Scene, drop_id)
    if keep is None or drop is None:
        raise MergeError("scene not found")

    # Sprawdzamy PRZED przepieciem refow, potem obie strony wygladalyby na kanoniczne.
    keep_canonical = _has_canonical_ref(session, keep_id)
    drop_canonical = _has_canonical_ref(session, drop_id)

    _move_external_refs(session, keep_id=keep_id, drop_id=drop_id)
    _move_performers(session, keep_id=keep_id, drop_id=drop_id)
    _move_tags(session, keep_id=keep_id, drop_id=drop_id)
    _move_fingerprints(session, keep_id=keep_id, drop_id=drop_id)
    _move_playback_sources(session, keep_id=keep_id, drop_id=drop_id)
    _move_user_data(session, keep_id=keep_id, drop_id=drop_id)
    _coalesce_canonical_fields(
        keep, drop, keep_canonical=keep_canonical, drop_canonical=drop_canonical
    )

    session.delete(drop)
    session.flush()

    _repoint_pending_candidates(session, keep_id=keep_id, drop_id=drop_id, resolved_by=resolved_by)
    return keep


def _move_external_refs(session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID) -> None:
    drop_refs = (
        session.execute(select(SceneExternalRef).where(SceneExternalRef.scene_id == drop_id))
        .scalars()
        .all()
    )
    for ref in drop_refs:
        clash = session.execute(
            select(SceneExternalRef).where(
                SceneExternalRef.source_id == ref.source_id,
                SceneExternalRef.external_id == ref.external_id,
                SceneExternalRef.scene_id == keep_id,
            )
        ).scalar_one_or_none()
        if clash is not None:
            # Już mamy ref pod keep, usuń konkurencyjny pod drop
            session.delete(ref)
        else:
            ref.scene_id = keep_id


def _move_performers(session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID) -> None:
    drop_links = (
        session.execute(select(ScenePerformer).where(ScenePerformer.scene_id == drop_id))
        .scalars()
        .all()
    )
    for link in drop_links:
        clash = session.execute(
            select(ScenePerformer).where(
                ScenePerformer.scene_id == keep_id,
                ScenePerformer.performer_id == link.performer_id,
            )
        ).scalar_one_or_none()
        if clash is not None:
            if link.as_alias and not clash.as_alias:
                clash.as_alias = link.as_alias
            # Kasujemy wiersz drop-a, więc jego provenance przepadłaby razem z nim.
            # Przenosimy ją, gdy jest lepsza: kanon > scraper > NULL. Inaczej merge
            # potrafiłby zdegradować obsadę potwierdzoną przez TPDB do „nie wiadomo skąd".
            if clash.source_id is None and link.source_id is not None:
                clash.source_id = link.source_id
            elif (
                link.source_id is not None
                and _is_canonical(session, link.source_id)
                and not _is_canonical(session, clash.source_id)
            ):
                clash.source_id = link.source_id
            session.delete(link)
        else:
            link.scene_id = keep_id


def _move_tags(session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID) -> None:
    drop_links = (
        session.execute(select(SceneTag).where(SceneTag.scene_id == drop_id))
        .scalars()
        .all()
    )
    for link in drop_links:
        clash = session.execute(
            select(SceneTag).where(
                SceneTag.scene_id == keep_id, SceneTag.tag_id == link.tag_id
            )
        ).scalar_one_or_none()
        if clash is not None:
            session.delete(link)
        else:
            link.scene_id = keep_id


def _move_fingerprints(session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID) -> None:
    drops = (
        session.execute(select(SceneFingerprint).where(SceneFingerprint.scene_id == drop_id))
        .scalars()
        .all()
    )
    for fp in drops:
        clash = session.execute(
            select(SceneFingerprint).where(
                SceneFingerprint.scene_id == keep_id,
                SceneFingerprint.kind == fp.kind,
                SceneFingerprint.value == fp.value,
            )
        ).scalar_one_or_none()
        if clash is not None:
            session.delete(fp)
        else:
            fp.scene_id = keep_id


def _move_user_data(session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID) -> None:
    """Ulubione, postep odtwarzania, rozdzialy filmow i zgloszenia z `drop` na `keep`.

    favorite_scenes i scene_play_progress maja FK `ondelete=CASCADE`, wiec skasowanie
    `drop` po cichu wymazywalo ludziom ulubione i "Continue watching" przy kazdym dedupie
    (przeglad kodu 2.11.2026; filmy maja to od 2026-09-02 w movie_merge). Gdy urzadzenie
    ma juz wpis na `keep`, ten z `drop` idzie z kaskada. Rozdzialy i zgloszenia maja
    SET NULL, wiec bez przepiecia gubily scene.
    """
    params = {"keep": str(keep_id), "drop": str(drop_id)}
    for tabela in ("favorite_scenes", "scene_play_progress", "watch_later_scenes"):
        session.execute(
            text(
                f"UPDATE {tabela} SET scene_id = :keep WHERE scene_id = :drop "
                f" AND device_id NOT IN (SELECT device_id FROM {tabela} WHERE scene_id = :keep)"
            ),
            params,
        )
    for tabela in ("movie_chapters", "bug_reports"):
        session.execute(
            text(f"UPDATE {tabela} SET scene_id = :keep WHERE scene_id = :drop"), params
        )


def _move_playback_sources(session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID) -> None:
    """Przepnij playback_sources z `drop` na `keep`.

    Wcześniej merge_scenes NIE ruszał playback_sources → CASCADE (ON DELETE) kasował
    je razem z `drop` sceną. Dla cross-source merdży (tpdb↔stashdb canonical, zwykle
    bez tube-playbacku) nie bolało, ale phash_exact / tube-dup merge GUBIŁ linki do
    odtwarzania. Unique constraint `(origin, page_url)` jest GLOBALNY → drop i keep nie
    mogą współdzielić tego samego źródła, więc samo przepięcie scene_id nie grozi kolizją.
    """
    session.execute(
        update(PlaybackSource)
        .where(PlaybackSource.scene_id == drop_id)
        .values(scene_id=keep_id)
    )


def _coalesce_canonical_fields(
    keep: Scene, drop: Scene, *, keep_canonical: bool = False, drop_canonical: bool = False
) -> None:
    """Wypełnij braki w `keep` polami z `drop`. Nie nadpisuje istniejących wartości."""
    if not keep.description and drop.description:
        keep.description = drop.description
    if not keep.duration_sec and drop.duration_sec:
        keep.duration_sec = drop.duration_sec
    if not keep.code and drop.code:
        keep.code = drop.code
    if not keep.director and drop.director:
        keep.director = drop.director
    if not keep.release_date and drop.release_date:
        keep.release_date = drop.release_date
    if not keep.studio_id and drop.studio_id:
        keep.studio_id = drop.studio_id
    # Tytul z TPDB/StashDB to prawdziwy tytul sceny. Tube dokleja do niego studio, obsade
    # i date ("Milfy 26 09 16 Koda Monroe Voluptuous Therapist ..."), wiec sama zasada
    # "dluzszy wygrywa" podmieniala czysty tytul na zasmiecony: 491 scen kanonicznych przy
    # pierwszym przebiegu studio_title_dedup (2026-09-18). Dluzszy wygrywa juz tylko
    # miedzy scenami tego samego rodzaju.
    take_drop_title = bool(drop.title) and (
        (drop_canonical and not keep_canonical)
        or (drop_canonical == keep_canonical and len(drop.title) > len(keep.title or ""))
    )
    if take_drop_title:
        keep.title = drop.title
        keep.title_normalized = drop.title_normalized
    # created_at = najwcześniejsze "first seen" obu scen. NEW badge (apka) bazuje na
    # created_at; gdy dedup wybierze świeży re-ingest/mirror jako `keep`, stara treść
    # dostawałaby fałszywe NEW po merdżu (report f17799b3). Bierzemy min → zdeduplikowana
    # scena zachowuje datę pierwszego pojawienia, nie datę re-ingestu.
    if drop.created_at and keep.created_at and drop.created_at < keep.created_at:
        keep.created_at = drop.created_at
    # backfill: scalona scena jest backfillem TYLKO gdy OBIE były backfillem. Jeśli
    # którakolwiek była świeża (backfill=False), treść jest realnie nowa, więc zdjęcie
    # flagi przywraca jej status "nowa" (review 5: fresh scena scalona w martwy dup nie
    # może na stałe stracić NEW przez to że keep był backfillem).
    keep.backfill = bool(keep.backfill and drop.backfill)


def repointed_pair(
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    *,
    keep_id: uuid.UUID,
    drop_id: uuid.UUID,
    taken: set[frozenset[uuid.UUID]],
) -> tuple[uuid.UUID, uuid.UUID] | None:
    """Para po zamianie `drop` na `keep`, albo None, gdy wyszloby keep~keep albo para, ktora
    juz jest w `taken` (w dowolnej kolejnosci). Przyjeta para trafia do `taken`."""
    left = keep_id if left_id == drop_id else left_id
    right = keep_id if right_id == drop_id else right_id
    pair = frozenset((left, right))
    if left == right or pair in taken:
        return None
    taken.add(pair)
    return left, right


def _repoint_pending_candidates(
    session: Session, *, keep_id: uuid.UUID, drop_id: uuid.UUID, resolved_by: str | None
) -> None:
    """Oczekujace pary z usunieta scena przepinamy na `keep` (przeglad kodu 2.11.2026).

    Wczesniej szly do rejected, a para drop~X to po scaleniu dalej pytanie keep~X; bulk_dedup
    uznawal ja potem za rozstrzygnieta i juz do niej nie wracal. Zamykamy tylko pare samego
    scalenia (keep~drop, status merged) i duble par, ktore juz sa (dowolny status: odrzucona
    przez czlowieka zostaje odrzucona). Auto_merged/merged zostawiamy jako audit.
    """
    pending = (
        session.execute(
            select(MergeCandidate).where(
                MergeCandidate.kind == MergeKind.scene,
                MergeCandidate.status == MergeStatus.pending,
                or_(MergeCandidate.left_id == drop_id, MergeCandidate.right_id == drop_id),
            )
        )
        .scalars()
        .all()
    )
    if not pending:
        return
    others = {c.right_id if c.left_id == drop_id else c.left_id for c in pending}
    taken = {
        frozenset(row)
        for row in session.execute(
            select(MergeCandidate.left_id, MergeCandidate.right_id).where(
                MergeCandidate.kind == MergeKind.scene,
                or_(
                    and_(MergeCandidate.left_id == keep_id, MergeCandidate.right_id.in_(others)),
                    and_(MergeCandidate.right_id == keep_id, MergeCandidate.left_id.in_(others)),
                ),
            )
        ).all()
    }
    now = datetime.now(UTC)
    for c in pending:
        pair = repointed_pair(c.left_id, c.right_id, keep_id=keep_id, drop_id=drop_id, taken=taken)
        if pair is not None:
            c.left_id, c.right_id = pair
            continue
        merged = {c.left_id, c.right_id} == {keep_id, drop_id}
        c.status = MergeStatus.merged if merged else MergeStatus.rejected
        c.resolved_at = now
        c.resolved_by = resolved_by or "auto:scene_dropped"
