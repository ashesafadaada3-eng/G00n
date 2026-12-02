"""Resolver tagów. Tag identyfikuje slug (case-insensitive)."""
from __future__ import annotations

import re

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models.tag import Tag
from app.normalize.scenes import NormalizedTag
from app.normalize.tag_stoplist import is_junk_tag
from app.normalize.tag_synonyms import canonical_tag_slug
from app.normalize.text import slugify

_ALTKEY_RE = re.compile(r"[^a-z0-9]")


def _altkey(value: str) -> str:
    """Alnum-klucz nazwy tagu: lower + usunięcie wszystkiego poza [a-z0-9]. Zwija
    warianty pisowni tego samego pojęcia (Blowjob/Blow Job/Bigtits, mojibake CJK →
    czysty rdzeń). Musi być zgodny z indeksem ix_tags_name_altkey."""
    return _ALTKEY_RE.sub("", value.strip().lower())


def _resolve_by_altkey(session: Session, name: str) -> Tag | None:
    """Znajdź istniejący kanoniczny tag o tym samym alnum-kluczu nazwy (największy
    scene_count wygrywa). Zapobiega regeneracji duplikatów: nowy wariant "Deep Throat"
    trafia do istniejącego "deepthroat" zamiast tworzyć osobny tag. Używa indeksu
    funkcyjnego ix_tags_name_altkey."""
    return resolve_tags_by_altkey(session, [name]).get(name)


def resolve_tags_by_altkey(session: Session, names) -> dict[str, Tag]:
    """`_resolve_by_altkey` dla wielu nazw jednym zapytaniem: {nazwa: tag} dla trafień.

    Po zapytaniu na nazwę enrich-tags robił N+1 przy kilku nowych nazwach ze strony
    tuba (Sentry GOON-5F).
    """
    # Liczba mnoga. Alnum-klucz z natury jej NIE łapie ("blowjob" != "blowjobs"), więc
    # duplikaty odrastały mimo tamtej prewencji (audyt 2026-08-02: 1944 pary, m.in.
    # Blowjob/Blowjobs, Teen/Teens, Cumshot/Cumshots). Próbujemy obu kierunków: nowe
    # "Blowjobs" trafia w istniejące "Blowjob", a nowe "Blowjob" w istniejące "Blowjobs".
    # Tylko proste `+s`, form nieregularnych (panty/panties) świadomie nie ruszamy, bo
    # zbyt łatwo o fałszywy zlew (glass/glasses, bra/bras). Dokładny klucz ma pierwszeństwo.
    keys: dict[str, tuple[str, str | None]] = {}
    for name in names:
        key = _altkey(name)
        if not key:
            continue
        alt = key + "s" if not key.endswith("s") else key[:-1]
        keys[name] = (key, alt if len(alt) >= 3 else None)
    wanted = {k for k, _ in keys.values()} | {a for _, a in keys.values() if a}
    if not wanted:
        return {}
    expr = func.regexp_replace(func.lower(func.btrim(Tag.name)), "[^a-z0-9]", "", "g")
    best: dict[str, Tag] = {}
    for key, tag in session.execute(
        select(expr, Tag).where(expr.in_(wanted)).order_by(Tag.scene_count.desc())
    ).all():
        best.setdefault(key, tag)
    out: dict[str, Tag] = {}
    for name, (key, alt) in keys.items():
        tag = best.get(key) or (best.get(alt) if alt else None)
        if tag is not None:
            out[name] = tag
    return out


def _canonical_dup2_slug(session: Session, slug: str) -> str:
    """Kanonizuje numbered-duplicate slug `<base>2` → `<base>`.

    TPDB taxonomy emituje zduplikowane tagi z suffixem `2` (name "Bubble Butt2").
    `slugify` daje `bubble-butt2` (bez separatora przed cyfrą) → bez tego osobny tag
    obok `bubble-butt` z tysiącami scen (dup-tag bug 2026-06-06). Gdy slug kończy się literą+"2" i baza istnieje jako
    tag, używamy bazy. Warunek `[-2].isalpha()` wyklucza legit sufiksy gdzie cyfra jest
    znacząca (milf-30, teen18, nie kończą się "2"; chroni też przed "...22")."""
    if len(slug) > 1 and slug[-1] == "2" and slug[-2].isalpha():
        base = slug[:-1]
        if session.execute(select(Tag.id).where(Tag.slug == base)).first():
            return base
    return slug


def resolve_tag(session: Session, *, norm: NormalizedTag) -> Tag | None:
    slug = norm.slug or slugify(norm.name)
    # Tag z samych emoji albo znakow bez transliteracji daje pusty slug, a wszystkie takie
    # zlewaly sie w jeden tag "" (przeglad kodu 2.11.2026).
    if not slug:
        return None
    # DB columns: name VARCHAR(128), slug VARCHAR(128). Scraper occasionally
    # captures multi-tag composite URLs (e.g. /tags/face-sitting-fake-tits-...)
    # which break the insert. Reject anything >120 chars instead of crashing
    # the whole ingest batch.
    if len(slug) > 120:
        return None
    # Tagi czysto marketingowe ("porn", "hot", "premium") odrzucamy na wejsciu, zeby
    # nie wracaly przy kazdym re-scrape. Patrz app/normalize/tag_stoplist.py.
    if is_junk_tag(slug):
        return None
    # Wariant scalonego synonimu ("big-boobs") idzie do tagu, ktory zostal ("big-tits"),
    # inaczej odrastalby przy kazdym imporcie (app/normalize/tag_synonyms.py, 18.11.2026).
    slug = canonical_tag_slug(slug)
    slug = _canonical_dup2_slug(session, slug)
    tag = session.execute(select(Tag).where(Tag.slug == slug)).scalar_one_or_none()
    if tag is not None:
        return tag

    name = (norm.name or "").strip() or slug.replace("-", " ").title()
    # Prewencja regeneracji duplikatów: zanim utworzymy nowy tag, sprawdź czy istnieje
    # kanoniczny o tym samym alnum-kluczu nazwy (wariant pisowni). Jeśli tak, reużyj go.
    existing = _resolve_by_altkey(session, name)
    if existing is not None:
        return existing
    if len(name) > 120:
        name = name[:120]
    # Concurrent insert race: worker scraper + API enrich_tags_from_tube oba
    # robią lookup→insert na tym samym slug ('hardcore-sex'), oba widzą NULL,
    # oba próbują INSERT, drugi pada UniqueViolation uq_tags_slug (Sentry GOON-H,
    # 5 events od 2026-05-12). ON CONFLICT DO NOTHING + re-SELECT po slug
    # załatwia atomowo, Postgres serializuje na unique index.
    stmt = (
        pg_insert(Tag.__table__)
        .values(name=name, slug=slug)
        .on_conflict_do_nothing(index_elements=["slug"])
    )
    session.execute(stmt)
    return session.execute(select(Tag).where(Tag.slug == slug)).scalar_one_or_none()


