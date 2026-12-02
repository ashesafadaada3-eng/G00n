"""M2: prosty resolver performera.

Ścieżki:
  0. (tylko z `context_title`, czyli sceny z tubow) jednowyrazowa nazwa rozwinieta z tytulu:
     „Kitana" przy tytule „Kitana Montana - ..." → Kitana Montana, zlepek „NikkiBenz" →
     Nikki Benz. Bez zapisu refa, bo zalezy od tytulu.
  1. exact external_ref dla source → update.
  2. name_normalized match w `performers` → reuse + dopnij external_ref.
  3. alias_normalized match w `performer_aliases` → reuse parent + external_ref
     (jednowyrazowe tylko, gdy nie sa popularnym imieniem, patrz nizej).
  4. insert nowego.

Jednowyrazowe aliasy bedace popularnym imieniem nie rozstrzygaja (2026-10-23, zgloszenie fab7daad): 44% aliasow to
pojedyncze imiona („Lucie", „Sophie", „Mike"), a tuby czesto podaja tylko imie. fullporner
podal „lucie" przy tytule „Lucie Wild - Anal Sex" i scena dostala Silvie Palme (alias
„Lucie"); ref z tuba przypinal potem kazda „lucie" do niej. 6714 takich refow w bazie.

(Fuzzy / triage merge_candidates: M8.)
"""
from __future__ import annotations

import logging
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.performer import Performer, PerformerAlias, PerformerExternalRef
from app.models.source import Source, SourceKind
from app.normalize.breasts import cup_rank
from app.normalize.scenes import NormalizedPerformer
from app.normalize.text import normalize_person, slugify

log = logging.getLogger(__name__)

# Krotszych slow nie rozwijamy ani nie sklejamy: „Ana", „Eva" pasuja do zbyt wielu osob.
_EXPAND_MIN_LEN = 4
_GLUED_MIN_LEN = 6
# Tytuly tubow lacza czlony kreskami, przecinkami i nawiasami; osoba nie przechodzi przez nie.
_SEGMENT_RE = re.compile(r"[,;|()\[\]/]|\s[\u2013\u2014-]\s")


def ambiguous_single_name(session: Session, token: str) -> bool:
    """Czy jednowyrazowa nazwa to popularne imie, a nie pseudonim.

    „sophie" zaczyna setki nazwisk i jest aliasem wielu osob, wiec alias nic nie rozstrzyga.
    „nicoluva" jest aliasem jednej osoby i niczyim imieniem, wiec wskazuje ja pewnie.
    """
    starts = session.execute(
        select(func.count()).select_from(
            select(Performer.id).where(Performer.name_normalized.like(f"{token} %")).limit(3).subquery()
        )
    ).scalar_one()
    if starts >= 3:
        return True
    owners = session.execute(
        select(func.count(func.distinct(PerformerAlias.performer_id))).where(
            PerformerAlias.alias_normalized == token
        )
    ).scalar_one()
    return owners >= 2


def _expand_single_token(session: Session, token: str, title: str, *, glued: bool = True) -> Performer | None:
    """Jednowyrazowa nazwa z tuba → osoba, ktorej PELNA nazwa stoi w tytule.

    Kandydaci to nazwy i aliasy wielowyrazowe zaczynajace sie albo konczace na tym slowie
    („kitana" → „kitana montana", „lynx" → „angie lynx") oraz zlepek rowny nazwie bez
    spacji („nikkibenz" → „nikki benz"). Nazwisko doszlo 2026-10-26: sxyprn podpinal
    smiecia „Lynx" (110 scen) pod tytuly z Angie i Luna Lynx (zgloszenie 38c4f80e).
    Wygrywa tylko jednoznaczny kandydat z tytulu; przy remisie wybieramy osobe z najwieksza
    liczba scen, ale tylko gdy nazwa jest jej nazwa glowna, nie aliasem.
    """
    if len(token) < _EXPAND_MIN_LEN:
        return None
    # Dwu- i trzywyrazowe fragmenty tytulu zaczynajace sie i konczace na tym slowie,
    # porownywane dokladnie (indeks btree). Prefiks z LIMIT gubil osobe przy popularnych
    # imionach.
    grams: set[str] = set()
    for segment in _SEGMENT_RE.split(title):
        toks = normalize_person(segment).split()
        for i, t in enumerate(toks):
            if t == token:
                grams.update(" ".join(toks[i:i + k]) for k in (2, 3) if i + k <= len(toks))
                grams.update(" ".join(toks[i - k + 1:i + 1]) for k in (2, 3) if i - k + 1 >= 0)
    cands: dict[uuid.UUID, tuple[bool, int]] = {}  # performer_id -> (glowna nazwa, scene_count)
    if grams:
        for pid, scenes in session.execute(
            select(Performer.id, Performer.scene_count).where(Performer.name_normalized.in_(grams))
        ):
            cands[pid] = (True, scenes or 0)
        for (pid,) in session.execute(
            select(PerformerAlias.performer_id).where(PerformerAlias.alias_normalized.in_(grams))
        ):
            cands.setdefault(pid, (False, 0))
    if glued and len(token) >= _GLUED_MIN_LEN:
        for pid, scenes in session.execute(
            select(Performer.id, Performer.scene_count).where(
                Performer.name_normalized.like(f"{token[:3]}%"),
                Performer.name_normalized.contains(" "),
                func.replace(Performer.name_normalized, " ", "") == token,
            ).limit(5)
        ):
            cands.setdefault(pid, (True, scenes or 0))
    if not cands:
        return None
    if len(cands) > 1:
        primary = sorted((-s, pid) for pid, (is_main, s) in cands.items() if is_main)
        if not primary:
            return None
        return session.get(Performer, primary[0][1])
    return session.get(Performer, next(iter(cands)))


def resolve_performer(
    session: Session,
    *,
    norm: NormalizedPerformer,
    source_id: uuid.UUID,
    context_title: str | None = None,
) -> Performer:
    single_token = " " not in norm.name_normalized.strip()
    if single_token and context_title:
        expanded = _expand_single_token(session, norm.name_normalized.strip(), context_title)
        if expanded is not None:
            return expanded

    if norm.external_id:
        ref = session.execute(
            select(PerformerExternalRef).where(
                PerformerExternalRef.source_id == source_id,
                PerformerExternalRef.external_id == norm.external_id,
            )
        ).scalar_one_or_none()
        if ref is not None:
            performer = session.get(Performer, ref.performer_id)
            assert performer is not None
            _update_performer_fields(performer, norm)
            _ensure_aliases(session, performer.id, norm, source_id)
            return performer

    # name_normalized i alias_normalized nie mają unique constraint w schemacie, historycznie
    # się zdarzają duplikaty (np. ten sam name_normalized dla różnych Performer rows po niefortunych
    # ingestach). Bierzemy pierwszy stabilny match (po id) zamiast wybuchać.
    # Pusty klucz (nazwa z samych znakow spoza alfabetu lacinskiego): wszystkie takie osoby
    # pasowaly do pierwszej utworzonej. Wtedy tylko dokladna nazwa, bez aliasow.
    empty_key = not norm.name_normalized.strip()
    name_col = Performer.canonical_name if empty_key else Performer.name_normalized
    name_val = norm.canonical_name if empty_key else norm.name_normalized
    performer = session.execute(
        select(Performer).where(name_col == name_val).order_by(Performer.id).limit(1)
    ).scalars().first()
    # Dwie rozne osoby z kanonu (np. dwie "Kira" w StashDB): ta sama nazwa, ale znaleziona
    # osoba ma juz ref z tego zrodla pod innym ID, wiec to ktos inny (przeglad kodu 2.11.2026).
    if performer is not None and norm.external_id and _has_other_canonical_ref(
        session, performer.id, source_id, norm.external_id
    ):
        performer = None
        empty_key = True  # aliasy tez pomijamy, prowadzilyby do tej samej osoby

    if performer is None and not empty_key and (
        not single_token or not ambiguous_single_name(session, norm.name_normalized.strip())
    ):
        alias_match = session.execute(
            select(PerformerAlias)
            .where(PerformerAlias.alias_normalized == norm.name_normalized)
            .order_by(PerformerAlias.performer_id)
            .limit(1)
        ).scalars().first()
        if alias_match is not None:
            performer = session.get(Performer, alias_match.performer_id)

    if performer is None:
        performer = Performer(
            canonical_name=norm.canonical_name,
            name_normalized=norm.name_normalized,
            slug=_unique_slug(session, norm.slug or slugify(norm.canonical_name) or "performer"),
            gender=norm.gender,
            birth_date=norm.birth_date,
            country=norm.country,
        )
        _update_breasts(performer, norm)
        session.add(performer)
        session.flush()
        log.debug("performer create id=%s name=%s", performer.id, performer.canonical_name)
    else:
        _update_performer_fields(performer, norm)

    if norm.external_id:
        existing_ref = session.execute(
            select(PerformerExternalRef).where(
                PerformerExternalRef.source_id == source_id,
                PerformerExternalRef.external_id == norm.external_id,
            )
        ).scalar_one_or_none()
        if existing_ref is None:
            session.add(
                PerformerExternalRef(
                    source_id=source_id,
                    external_id=norm.external_id,
                    performer_id=performer.id,
                    confidence=1.0,
                )
            )

    _ensure_aliases(session, performer.id, norm, source_id)
    return performer


_CANONICAL_SOURCE: dict[uuid.UUID, bool] = {}


def _has_other_canonical_ref(
    session: Session, performer_id: uuid.UUID, source_id: uuid.UUID, external_id: str
) -> bool:
    """Czy osoba ma juz ref z tego samego kanonicznego zrodla (TPDB, StashDB) pod innym ID.
    Dla scraperow nie: tam ta sama osoba bywa pod roznymi slugami tuba."""
    canonical = _CANONICAL_SOURCE.get(source_id)
    if canonical is None:
        kind = session.execute(select(Source.kind).where(Source.id == source_id)).scalar()
        canonical = kind in (SourceKind.tpdb, SourceKind.stashdb)
        _CANONICAL_SOURCE[source_id] = canonical
    if not canonical:
        return False
    return session.execute(
        select(PerformerExternalRef.external_id).where(
            PerformerExternalRef.performer_id == performer_id,
            PerformerExternalRef.source_id == source_id,
            PerformerExternalRef.external_id != external_id,
        ).limit(1)
    ).first() is not None


def _update_performer_fields(performer: Performer, norm: NormalizedPerformer) -> None:
    if norm.gender and not performer.gender:
        performer.gender = norm.gender
    if norm.birth_date and not performer.birth_date:
        performer.birth_date = norm.birth_date
    if norm.country and not performer.country:
        performer.country = norm.country
    _update_breasts(performer, norm)


def _update_breasts(performer: Performer, norm: NormalizedPerformer) -> None:
    """Biust tylko uzupelniamy, jak reszte pol (app/normalize/breasts.py)."""
    cup = getattr(norm, "cup_size", None)
    if cup and not performer.cup_size:
        performer.cup_size = cup
        performer.cup_rank = cup_rank(cup)
    band = getattr(norm, "band_size", None)
    if band and not performer.band_size:
        performer.band_size = band
    kind = getattr(norm, "breast_type", None)
    if kind and not performer.breast_type:
        performer.breast_type = kind


def _ensure_aliases(
    session: Session,
    performer_id: uuid.UUID,
    norm: NormalizedPerformer,
    source_id: uuid.UUID,
) -> None:
    seen: set[str] = set()
    for alias, alias_norm in zip(norm.aliases, norm.aliases_normalized, strict=True):
        if not alias_norm or alias_norm in seen or alias_norm == norm.name_normalized:
            continue
        seen.add(alias_norm)
        existing = session.execute(
            select(PerformerAlias.id).where(
                PerformerAlias.performer_id == performer_id,
                PerformerAlias.alias_normalized == alias_norm,
            )
        ).first()
        if existing is None:
            session.add(
                PerformerAlias(
                    performer_id=performer_id,
                    alias=alias,
                    alias_normalized=alias_norm,
                    source_id=source_id,
                )
            )


def _unique_slug(session: Session, base: str) -> str:
    candidate = base
    n = 1
    while session.execute(select(Performer.id).where(Performer.slug == candidate)).first():
        n += 1
        candidate = f"{base}-{n}"
    return candidate
