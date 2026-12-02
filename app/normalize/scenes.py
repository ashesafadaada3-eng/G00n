"""Mapowanie RawScene/RawPerformer/RawStudio/RawTag → znormalizowane DTO gotowe do upsertu.

Normalizacja = wyliczenie pól indeksujących (`*_normalized`, `slug`). Surowe pola jak
`title`, `release_date` przekazujemy bez zmian, kanon wybiera resolver.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from app.connectors.base import (
    RawPerformer,
    RawPlaybackSource,
    RawScene,
    RawStudio,
    RawTag,
)
from app.normalize.breasts import CUP_RANK
from app.normalize.images import normalize_image_url
from app.normalize.tag_inference import infer_tag_slugs
from app.normalize.text import (
    clean_description,
    clean_text,
    normalize,
    normalize_person,
    slugify,
)


@dataclass
class NormalizedTag:
    name: str
    slug: str
    # Optional, `resolve_tag` keys on slug and `Tag` has no external_id column.
    external_id: str | None = None


@dataclass
class NormalizedStudio:
    name: str
    name_normalized: str
    slug: str
    external_id: str | None
    parent_external_id: str | None
    parent_name: str | None
    network: str | None
    homepage_url: str | None


@dataclass
class NormalizedPerformer:
    canonical_name: str
    name_normalized: str
    slug: str
    external_id: str | None
    aliases: list[str]
    aliases_normalized: list[str]
    gender: str | None
    birth_date: date | None
    country: str | None
    as_alias_in_scene: str | None
    cup_size: str | None = None
    band_size: int | None = None
    breast_type: str | None = None


@dataclass
class NormalizedScene:
    external_id: str
    title: str
    title_normalized: str
    slug: str
    release_date: date | None
    description: str | None
    duration_sec: int | None
    code: str | None
    director: str | None
    url: str | None

    studio: NormalizedStudio | None = None
    performers: list[NormalizedPerformer] = field(default_factory=list)
    tags: list[NormalizedTag] = field(default_factory=list)

    fingerprints: list[tuple[str, str]] = field(default_factory=list)
    """Lista (kind, value), np. [('phash', 'abc...'), ('oshash', '...')]."""

    playback_sources: list[RawPlaybackSource] = field(default_factory=list)
    """Linki do odtwarzania (passthrough, resolver dorzuca do tabeli playback_sources)."""

    cross_source_refs: dict[str, str] = field(default_factory=dict)
    """Mapowanie source_name → external_id deklarowane przez źródło z którego pochodzi
    ta scena (np. StashDB ujawnia tpdb_id w `urls`)."""


def normalize_tag(raw: RawTag) -> NormalizedTag:
    name = clean_text(raw.name) or raw.name
    return NormalizedTag(
        name=name,
        slug=raw.slug or slugify(name),
        external_id=raw.external_id,
    )


def _merge_inferred_tags(raw_tags: list[RawTag], *, title: str) -> list[NormalizedTag]:
    """Tagi z connectora + tagi wywnioskowane z tytułu (`infer_tag_slugs`).

    Tube'y (96% grywalnego katalogu) przychodzą prawie bez tagów, tylko 16%
    tube-only scen ma jakikolwiek tag, vs 99% scen zmatchowanych z TPDB/StashDB.
    `infer_tag_slugs` mapuje phrasy z tytułu na canonical slugi (zgrane z DB), więc
    resolve_tag trafia w istniejące Tag rows. Union, nie nadpisanie: gdy scena potem
    zmergeuje się z TPDB, tagi się sumują. Inference odpalamy dla KAŻDEJ sceny,
    dla canonical to no-op (już mają komplet), dla tube to wypełnienie braku.
    """
    tags = [normalize_tag(t) for t in raw_tags]
    seen = {t.slug for t in tags}
    for slug in infer_tag_slugs(title):
        if slug in seen:
            continue
        seen.add(slug)
        tags.append(NormalizedTag(name=slug.replace("-", " ").title(), slug=slug, external_id=None))
    return tags


def normalize_studio(raw: RawStudio) -> NormalizedStudio:
    name = clean_text(raw.name) or raw.name
    return NormalizedStudio(
        name=name,
        name_normalized=normalize(name),
        slug=raw.slug or slugify(name),
        external_id=raw.external_id,
        parent_external_id=raw.parent_external_id,
        parent_name=raw.parent_name,
        network=raw.network,
        homepage_url=raw.homepage_url,
    )


_GENDER_ALIASES = {
    "female": "female",
    "f": "female",
    "male": "male",
    "m": "male",
    "transgender female": "transgender_female",
    "trans female": "transgender_female",
    "trans-female": "transgender_female",
    "transgender_female": "transgender_female",
    "transgender male": "transgender_male",
    "trans male": "transgender_male",
    "trans-male": "transgender_male",
    "transgender_male": "transgender_male",
    "non binary": "non_binary",
    "non-binary": "non_binary",
    "nonbinary": "non_binary",
    "non_binary": "non_binary",
    "intersex": "intersex",
    "unknown": "unknown",
}


def _normalize_gender(value: str | None) -> str | None:
    """TPDB/StashDB zwracają warianty z spacjami/myślnikami. Normalizujemy do enum
    `performer_gender` w bazie. Wartość niezmapowana → None (NULL w DB)."""
    if not value:
        return None
    return _GENDER_ALIASES.get(value.strip().lower())


def normalize_performer(raw: RawPerformer) -> NormalizedPerformer:
    # "Molly O&#039;Connor" byla osobna osoba obok "Molly O'Connor" (42 takie, 2026-11-09).
    name = clean_text(raw.name) or raw.name
    aliases = list(dict.fromkeys(a for a in (clean_text(x) for x in raw.aliases) if a))
    return NormalizedPerformer(
        canonical_name=name,
        name_normalized=normalize_person(name),
        slug=slugify(name),
        external_id=raw.external_id,
        aliases=aliases,
        aliases_normalized=[normalize_person(a) for a in aliases],
        gender=_normalize_gender(raw.gender),
        birth_date=raw.birth_date,
        country=raw.country,
        as_alias_in_scene=raw.as_alias_in_scene,
        cup_size=raw.cup_size if raw.cup_size in CUP_RANK else None,
        band_size=raw.band_size if raw.band_size and 26 <= raw.band_size <= 50 else None,
        breast_type=raw.breast_type if raw.breast_type in ("natural", "fake") else None,
    )


#: Ile dni w przod jeszcze uznajemy date premiery za wiarygodna. Studia zapowiadaja
#: sceny z niewielkim wyprzedzeniem, ale data odlegla o miesiace to literowka w roku
#: albo blad parsera. Takie daty sa szkodliwe, bo listy sortowane po premierze pinuja
#: je na stale na gorze: dwie sceny porndish (najdalsza 2026-12-02, dodana w maju)
#: siedzialy nad wszystkim, przez co serwis wygladal, jakby przestal ingestowac
#: (zgloszenie de732da2). Odrzucamy je, czyli scena sortuje sie po dacie dodania.
_MAX_FUTURE_RELEASE_DAYS = 14


def _sane_release_date(value):
    if value is None:
        return None
    return None if value > date.today() + timedelta(days=_MAX_FUTURE_RELEASE_DAYS) else value


#: Gorna granica dlugosci sceny; wyzej to sklejony live albo pomylka jednostek, a dlugosc
#: idzie do dedupu (ten sam prog co app/extractors/duration_extract.py).
_MAX_SANE_SCENE_SEC = 6 * 3600


def _sane_duration(value: int | None) -> int | None:
    """Dolnego progu tu nie ma: krotki klip ma zostac krotki, zeby zlapala go bramka importu."""
    if not isinstance(value, int) or value <= 0 or value > _MAX_SANE_SCENE_SEC:
        return None
    return value


def _clean_sources(sources) -> list:
    out = []
    for ps in sources:
        upd = {}
        for attr in ("thumbnail_url", "animated_thumbnail_url"):
            val = getattr(ps, attr, None)
            fixed = normalize_image_url(val, base=ps.page_url) if val else val
            if fixed != val:
                upd[attr] = fixed
        out.append(ps.model_copy(update=upd) if upd else ps)
    return out


def normalize_scene(raw: RawScene) -> NormalizedScene:
    # Tuby oddaja tytuly z encjami HTML (`we&apos;re`) i mojibake (eporner), patrz `clean_text`.
    title = clean_text(raw.title)
    return NormalizedScene(
        external_id=raw.external_id,
        title=title,
        title_normalized=normalize(title),
        slug=slugify(title),
        release_date=_sane_release_date(raw.release_date),
        description=clean_description(raw.description),
        duration_sec=_sane_duration(raw.duration_sec),
        code=raw.code,
        director=raw.director,
        url=raw.url,
        studio=normalize_studio(raw.studio) if raw.studio else None,
        performers=[normalize_performer(p) for p in raw.performers],
        tags=_merge_inferred_tags(raw.tags, title=title),
        fingerprints=[(fp.kind, fp.value) for fp in raw.fingerprints],
        playback_sources=_clean_sources(raw.playback_sources),
        cross_source_refs=dict(raw.cross_source_refs),
    )
