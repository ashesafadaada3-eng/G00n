"""GET /scenes, lista i szczegóły scen z bazy kanonicznej."""
from __future__ import annotations

import collections
import logging
import math
import os
import re
import hashlib
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import (
    Date,
    and_,
    any_,
    bindparam,
    distinct,
    exists,
    false,
    func,
    literal,
    literal_column,
    or_,
    select,
    text,
    true,
    union,
)
from psycopg.errors import QueryCanceled
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, aliased

from app.auth import require_api_key

from app.api.schemas import (
    ExternalRefOut,
    PerformerOut,
    PlaybackSourceOut,
    SceneListOut,
    SceneOut,
    StudioOut,
    TagOut,
)
from app.db import get_session
from app.api.action_limits import check_action
from app.api.device import LEGACY_DEVICE, get_device_id
from app.models.favorite_scene import FavoriteScene
from app.models.watch_later import WatchLaterScene
from app.models.performer import Performer, PerformerExternalRef
from app.models.play_progress import ScenePlayProgress
from app.models.playback_source import PlaybackSource
from app import verticals
from app.models.scene import Scene, SceneExternalRef, ScenePerformer, SceneTag
from app.models.source import Source, SourceKind
from app.models.studio import Studio
from app.models.tag import Tag
from app.normalize.text import credited_alias

log = logging.getLogger(__name__)

router = APIRouter(prefix="/scenes", tags=["scenes"], dependencies=[Depends(require_api_key)])


#: Ile wynikow filtra bierze udzial w losowaniu (patrz sort=random z filtrem).
_RANDOM_POOL = 5000
# Koniec zakresu UUID: okno sort=random bez pelnych `window` id po punkcie startu.
_MAX_UUID = uuid.UUID(int=(1 << 128) - 1)

#: Feed "newest ingest" (glowny i sekcje JAV/Anime): najwiekszy udzial jednego zrodla na
#: stronie i ile pierwszych stron tak ukladamy (dalej zwykla kolejnosc po created_at).
#: Patrz _diversify_pages.
_FEED_MAX_SHARE = 1 / 3
_FEED_DIVERSE_PAGES = 8


def _diversify_pages(
    items: list[tuple[uuid.UUID, str]], page_size: int, max_share: float
) -> list[list[uuid.UUID]]:
    """Rozklada liste (id, zrodlo), juz w kolejnosci czasu, na strony tak, by jedno zrodlo
    zajmowalo najwyzej `max_share` strony, dopoki sa sceny z innych zrodel. Strona bierze
    najpierw najnowsze sceny w ramach limitu na zrodlo; gdy innych zrodel brakuje, dopelnia
    sie najstarszymi z nadmiaru, wiec zadna strona nie zostaje dziurawa i nic nie ginie.
    W obrebie strony i w obrebie zrodla kolejnosc czasu zostaje.

    Po co: eporner dokladal ~2 tys. anonimowych uploadow dziennie przy kilkuset nowych
    scenach z calej reszty i po odcieciu archiwum (backfill) zajmowal 121 ze 150 pozycji
    pierwszych trzech stron (2026-09-19).
    """
    cap = max(1, math.ceil(page_size * max_share))
    remaining = list(enumerate(items))
    pages: list[list[uuid.UUID]] = []
    while remaining:
        taken: list[tuple[int, tuple[uuid.UUID, str]]] = []
        overflow: list[tuple[int, tuple[uuid.UUID, str]]] = []
        counts: collections.Counter = collections.Counter()
        for pos, item in remaining:
            if len(taken) < page_size and counts[item[1]] < cap:
                taken.append((pos, item))
                counts[item[1]] += 1
            else:
                overflow.append((pos, item))
        while len(taken) < page_size and overflow:
            taken.append(overflow.pop(0))
        taken.sort(key=lambda t: t[0])
        pages.append([item[0] for _, item in taken])
        used = {pos for pos, _ in taken}
        remaining = [(pos, item) for pos, item in remaining if pos not in used]
    return pages


_VALID_SORTS = {
    "created_at",
    "release_date",
    "title",
    "studio",
    "random",
    "duration_desc",
    "duration_asc",
}


def _effective_date():
    """`release_date`, a gdy go brak, dzien trafienia sceny do katalogu.

    MUSI byc identyczne z wyrazeniem w `ix_scenes_effective_date_desc`, inaczej planner
    indeksu nie uzyje i wroci do pelnego skanu `scenes`. `created_at::date` NIE nadaje
    sie do indeksu, bo zalezy od strefy czasowej sesji (stable, nie immutable), stad
    jawne AT TIME ZONE 'UTC'.
    """
    return func.coalesce(
        Scene.release_date,
        func.cast(func.timezone("UTC", Scene.created_at), Date),
    )


def _effective_date_desc():
    return _effective_date().desc()

# TTL-cache dla count'u scen-z-żywym-playback (default lista bez filtra). Full-scan
# 1.69M scen + EXISTS ~950ms; liczba zmienia się wolno i jest przybliżona (header
# paginacji), więc 10-min cache w pamięci procesu API jest akceptowalny trade-off.
_DEFAULT_COUNT_CACHE: dict = {"ts": 0.0, "val": 0}
_DEFAULT_COUNT_TTL = 600.0

def _default_scene_count(session: Session) -> int:
    now = time.monotonic()
    if _DEFAULT_COUNT_CACHE["val"] and (now - _DEFAULT_COUNT_CACHE["ts"]) < _DEFAULT_COUNT_TTL:
        return _DEFAULT_COUNT_CACHE["val"]
    count_query = select(func.count()).select_from(
        select(Scene.id).where(
            exists(
                select(1).where(
                    PlaybackSource.scene_id == Scene.id,
                    PlaybackSource.dead_at.is_(None),
                )
            ),
            # Domyślny feed wyklucza wertykały (JAV, animacja) → licznik też.
            ~_vertical_source_exists(),
        ).subquery()
    )
    total = session.execute(count_query).scalar_one()
    _DEFAULT_COUNT_CACHE["ts"] = now
    _DEFAULT_COUNT_CACHE["val"] = total
    return total


# Wertykały (JAV, animacja) mają własne sekcje w apce i NIE wchodzą do głównego feedu.
# Definicje i uzasadnienie: `app/verticals.py`. Tu zostaje tylko budowa predykatu.
# `JAV_ORIGINS` re-eksportowane, bo importują je inne moduły i skrypty.
JAV_ORIGINS = verticals.JAV_ORIGINS


def _vertical_source_exists(vertical: str | None = None):
    """EXISTS żywego źródła z originem wertykału. `None` → DOWOLNY wertykał, czyli
    predykat, którym główny feed odcina je wszystkie naraz."""
    return exists(
        select(1).where(
            PlaybackSource.scene_id == Scene.id,
            PlaybackSource.dead_at.is_(None),
            PlaybackSource.origin.in_(verticals.origins_for(vertical)),
        )
    )


# Blacklisty (performer/studio/tag) są zwykle PUSTE (self-hosted, single-user). Mimo to
# 3 NOT EXISTS klauzule doklejały się do KAŻDEJ filtrowanej listy scen i były ewaluowane
# per-row, przy filtrze typu duży-tag/has_playback planer chodzi po ~176k scen, więc te
# puste-zawsze klauzule kosztowały ~3.4s (mega-tag „anal": 6.7s→3.3s po pominięciu).
# Cache'ujemy emptiness (TTL 5 min); gdy ktoś doda blacklist-wpis, w ciągu 5 min klauzule
# wracają. Patrz reference_scenes_list_perf / task #22.
# Cache per device_id (blacklisty są teraz device-scoped, bug 2026-06-08).
# Trzymamy, KTORE listy sa niepuste, nie tylko "czy cokolwiek": ukryte strony (2026-10-06)
# nie powinny doklejac trzech pustych NOT EXISTS po performerach/studiach/tagach.
# Dodanie i usuniecie wpisu czysci cache (invalidate_blacklist_cache), wczesniej pierwszy
# wpis dzialal dopiero po 5 minutach.
_BLACKLIST_EMPTY_CACHE: dict[str, tuple[float, frozenset[str]]] = {}
_BLACKLIST_EMPTY_TTL = 300.0


def invalidate_blacklist_cache(device_id: str) -> None:
    _BLACKLIST_EMPTY_CACHE.pop(device_id, None)


def _blacklist_kinds(session: Session, device_id: str) -> frozenset[str]:
    """Niepuste listy TEGO urzadzenia: podzbior {'performer', 'studio', 'tag', 'site'} plus
    wlaczone gotowe filtry (app/content_filters.py, np. 'lgbt')."""
    from app.models.blacklist import (
        BlacklistedPerformer,
        BlacklistedStudio,
        BlacklistedTag,
    )
    from app.models.content_filter import ContentFilter
    from app.models.hidden_site import HiddenSite
    now = time.monotonic()
    cached = _BLACKLIST_EMPTY_CACHE.get(device_id)
    if cached and (now - cached[0]) < _BLACKLIST_EMPTY_TTL:
        return cached[1]
    row = session.execute(
        select(
            exists(select(1).select_from(BlacklistedPerformer).where(BlacklistedPerformer.device_id == device_id)),
            exists(select(1).select_from(BlacklistedStudio).where(BlacklistedStudio.device_id == device_id)),
            exists(select(1).select_from(BlacklistedTag).where(BlacklistedTag.device_id == device_id)),
            exists(select(1).select_from(HiddenSite).where(HiddenSite.device_id == device_id)),
            exists(
                select(1)
                .select_from(ContentFilter)
                .where(ContentFilter.device_id == device_id, ContentFilter.name == "lgbt")
            ),
        )
    ).one()
    kinds = frozenset(
        k for k, present in zip(("performer", "studio", "tag", "site", "lgbt"), row) if present
    )
    _BLACKLIST_EMPTY_CACHE[device_id] = (now, kinds)
    return kinds


# Szukanie po tytule (GOON-73/75, pomiary 2026-09-22). Sa dwa dobre plany i planer nie
# umie wybrac miedzy nimi, bo nie wie, ile tytulow pasuje:
# - przejscie po indeksie sortu od najnowszych do 51. trafienia: popularne i srednie frazy
#   ("vo", "bad", "veronica") 10-110 ms, rzadkie ("jackerman") ponad 20 s, bo idzie przez
#   caly katalog;
# - indeks trigramow, potem sort wszystkich trafien: rzadkie 30-500 ms, popularne sekundy
#   ("mis" 6,5 s), a dwuliterowe ("vo") 44 s, bo bez trigramu indeks oddaje 4,3 mln wierszy.
# Dlatego najpierw przejscie z limitem czasu; nie zdazylo, to fraza jest rzadka i zwykly
# plan (trigramy) jest wlasciwy. Wiekszy histogram tytulow (migracja 0046) poprawil
# szacunki, ale srednie frazy dalej szly trigramami (0,2-1,3 s zamiast 10-110 ms).
# Zeby rzadkie frazy (nazwiska) i dalekie strony nie placily limitu na probe, szacujemy z
# probki tytulow ze statystyk Postgresa (1000 wartosci, ta sama, z ktorej planer liczy
# szacunek), ile scen trzeba przejsc: (offset + strona) / udzial trafien w probce. Na 115
# prawdziwych wyszukiwaniach przejscie wygrywalo zawsze do ~30 tys., wyzej i przy
# zawezeniu (tag, obsada, studio, dlugie minimum) zwykle nie miescilo sie w limicie.
_SEARCH_WALK_BUDGET_MS = 300
_SEARCH_WALK_MAX_SCAN = 30_000
# Fraza bez ciagu 3 liter/cyfr nie ma trigramu, wiec awaryjnego planu nie ma. Dluzszy
# limit, a po nim pusta lista: to zwykle stan w trakcie pisania ("q", "xz"). Przy
# zawezeniu (tag itp.) trafienia sa rzadsze, wiec limit wiekszy, zeby nie oddac pustej
# listy tam, gdzie wyniki sa.
_SEARCH_WALK_BUDGET_NO_TRGM_MS = 3000
_SEARCH_WALK_BUDGET_NO_TRGM_NARROWED_MS = 10_000
# Szukanie w jednym serwisie (ekran serwisu w apce, GOON-75): dla serwisu do tylu scen
# zaczynamy od jego scen (id z playback_sources, potem scenes.id = ANY), zamiast od
# calego katalogu. Czas zalezy od wielkosci serwisu, nie od frazy, a z trigramem
# Postgres laczy oba indeksy (BitmapAnd). Pomiar 2026-09-22: "sel" w hqporner 3,4 s ->
# 0,11 s, "brat" w fullmoviesxxx 2,9 s -> 0,15 s, "ai" 8,6 s -> 2,2 s. W duzym serwisie
# (sxyprn 108 tys., xvideos 444 tys.) przejscie od najnowszych trafia szybko, a samo
# pobranie i przeslanie tablicy id kosztuje 0,5-0,9 s (sxyprn "sislovesme" 0,12 -> 1,65 s).
_ORIGIN_DRIVEN_MAX_SCENES = 60_000
# Rzadka fraza (nazwisko): mniej niz tyle trafien w probce tytulow, czyli ponizej ~0,4%
# katalogu. Jej sceny najszybciej znajduja trigramy, bo jest ich malo. W serwisie
# (0,02-0,36 s) sciezka od serwisu placilaby tylko staly narzut tablicy id (~0,5 s),
# a przy sort=studio przejscie po studiach szuka trafien w kazdym z 33 tys. studiow
# ("sunny leone" 15 min), podczas gdy trigramy + sort trafien to 0,37 s.
_RARE_PHRASE_HITS = 4
# Lista jednego serwisu bez frazy (ekran serwisu w apce). Planer idzie od najnowszych scen
# calego katalogu i sprawdza, czy scena jest z tego serwisu. Dla serwisu, ktory stoi,
# jego sceny sa gleboko: superporn (37 tys., ostatnia 20.08) 92 s na strone 1, bo
# przejscie mijalo 1,1 mln nowszych scen; yespornvip 23 s (pomiar 2026-09-23). Dlatego
# przejscie dostaje limit czasu, a po nim lista zaczyna od scen serwisu. Limit 1 s, bo
# u zywych srednich serwisow przejscie trwa ok. 1 s (hdporngg), a start od scen serwisu
# kosztuje wtedy wiecej (5 s na zimno). Powyzej 150 tys. scen (porndoe 279 tys.) start
# od serwisu jest wolniejszy niz przejscie, wiec zostaje zwykly plan.
_ORIGIN_LIST_WALK_BUDGET_MS = 1000
_ORIGIN_LIST_MAX_SCENES = 150_000
_TRGM_RUN_RE = re.compile(r"[^\W_]{3}")
_TITLE_SAMPLE_TTL = 3600.0
_TITLE_SAMPLE: dict = {"ts": 0.0, "vals": ()}


def _title_sample(session: Session) -> tuple[str, ...]:
    """Histogram + najczestsze wartosci `scenes.title_normalized` z pg_stats (cache 1 h)."""
    now = time.monotonic()
    if _TITLE_SAMPLE["vals"] and now - _TITLE_SAMPLE["ts"] < _TITLE_SAMPLE_TTL:
        return _TITLE_SAMPLE["vals"]
    row = session.execute(
        text(
            "SELECT histogram_bounds::text::text[], most_common_vals::text::text[] "
            "FROM pg_stats WHERE schemaname = 'public' AND tablename = 'scenes' "
            "AND attname = 'title_normalized'"
        )
    ).first()
    vals = tuple((row[0] or []) + (row[1] or [])) if row else ()
    _TITLE_SAMPLE.update(ts=now, vals=vals)
    return vals


def _search_walk_ids(session: Session, ordered, off: int, want: int, budget_ms: int):
    """Id strony z `ordered` bez skanow bitmapowych i z limitem czasu; None po limicie.

    Bez bitmap indeks trigramow (GIN) odpada, wiec planer idzie po indeksie sortu i konczy
    na LIMIT. SAVEPOINT wycofujemy zawsze: SET LOCAL przezylby jego zwolnienie i reszta
    requestu (obsada, tagi, zrodla) szlaby bez bitmap i z limitem czasu. Nic nie tracimy,
    to sam odczyt, a id sa juz w Pythonie.
    """
    sp = session.begin_nested()
    try:
        session.execute(
            select(
                func.set_config("enable_bitmapscan", "off", True),
                func.set_config("statement_timeout", str(budget_ms), True),
            )
        )
        return list(
            session.execute(
                ordered.with_only_columns(Scene.id)
                .offset(literal_column(str(off)))
                .limit(literal_column(str(want)))
            ).scalars()
        )
    except OperationalError as e:
        if isinstance(e.orig, QueryCanceled):
            return None
        raise
    finally:
        sp.rollback()


def _search_walk_budget(q: str, off: int, want: int, narrowed: bool, sample) -> int | None:
    """Limit czasu (ms) na przejscie od najnowszych albo None, gdy od razu zwykly plan.

    `sample` to funkcja zwracajaca probke tytulow, wolana tylko gdy potrzebna.
    """
    if not _TRGM_RUN_RE.search(q):
        return _SEARCH_WALK_BUDGET_NO_TRGM_NARROWED_MS if narrowed else _SEARCH_WALK_BUDGET_NO_TRGM_MS
    if narrowed:
        return None
    vals = sample()
    needle = q.lower()
    hits = sum(needle in v for v in vals)
    if not hits or (off + want) * len(vals) / hits > _SEARCH_WALK_MAX_SCAN:
        return None
    return _SEARCH_WALK_BUDGET_MS


def _search_walk_rows(
    session: Session, ordered, q: str, off: int, want: int, narrowed: bool
) -> list[Scene] | None:
    """Strona wynikow szukania przejsciem od najnowszych; None = uzyj zwyklego planu."""
    budget = _search_walk_budget(q, off, want, narrowed, lambda: _title_sample(session))
    if budget is None:
        return None
    ids = _search_walk_ids(session, ordered, off, want, budget)
    if ids is None:
        # Bez trigramu zwykly plan czyta caly indeks (44 s), wiec lepiej pusto.
        return None if budget == _SEARCH_WALK_BUDGET_MS else []
    return _scenes_in_order(session, ids)


def _rare_title_phrase(q: str, sample) -> bool:
    """Fraza z trigramem, ktora w probce tytulow trafia rzadko (patrz _RARE_PHRASE_HITS).

    `sample` to funkcja zwracajaca probke tytulow, wolana tylko gdy potrzebna.
    """
    if not _TRGM_RUN_RE.search(q):
        return False
    needle = q.lower()
    return sum(needle in v for v in sample()) < _RARE_PHRASE_HITS


def _origin_driven_worth(q: str, sample) -> bool:
    """Czy szukanie w serwisie zaczac od jego scen: fraza bez trigramu albo popularna."""
    return not _rare_title_phrase(q, sample)


def _origin_scene_ids(
    session: Session, origin: str, max_scenes: int = _ORIGIN_DRIVEN_MAX_SCENES
) -> list[uuid.UUID] | None:
    """Id scen z zywym zrodlem serwisu albo None, gdy serwis jest za duzy na te sciezke.

    Wielkosc bierzemy z source_stats (liczone co 6 h), zeby dla xvideos nie ciagnac
    setek tysiecy id tylko po to, zeby je wyrzucic.
    """
    from app.models.source_stats import SourceStats

    size = session.execute(select(SourceStats.scenes).where(SourceStats.origin == origin)).scalar()
    if size is not None and size > max_scenes:
        return None
    ids = list(
        session.execute(
            select(PlaybackSource.scene_id)
            .where(PlaybackSource.origin == origin, PlaybackSource.dead_at.is_(None))
            .distinct()
            .limit(max_scenes + 1)
        ).scalars()
    )
    return ids if len(ids) <= max_scenes else None


_VERTICAL_POOL_TTL = 300.0
_VERTICAL_POOL_CACHE: dict[tuple[str, int], tuple[float, list[uuid.UUID]]] = {}
_VERTICAL_POOL_REFRESHING: set[tuple[str, int]] = set()
_VERTICAL_POOL_LOCK = threading.Lock()


def vertical_pool_limit(per_page: int = 50) -> int:
    """Wielkosc puli wertykalu dla strony feedu (ta sama co w list_scenes)."""
    return _FEED_DIVERSE_PAGES * per_page * 2 * 2


def _vertical_recent_ids(session: Session, vertical: str, limit: int) -> list[uuid.UUID]:
    """Najnowsze po created_at sceny wertykalu: pula do ukladania stron feedu JAV/Anime.

    Zwykla sciezka (filtry usera na indeksie created_at calego katalogu) przy 800
    kandydatach przechodzila dziesiatki tysiecy scen, bo JAV to ok. 2% katalogu: strona 1
    rosla z 1,1 s do 16 s. Samo wybranie puli kosztowalo 0,8 s dla JAV (pomiary 2026-10-26),
    ale jest wspolne dla wszystkich, bo blacklisty i stuby filtrujemy dopiero na niej. Stad
    5 min w pamieci procesu.

    Po 5 min zwracamy poprzednia pule od razu, a nowa liczy sie w tle: na zimnej bazie
    zapytanie trwa 5-8 s (Postgres idzie po scenach od najnowszej, JAV to 2%), wiec co 5 min
    ktos czekal na liste JAV kilka sekund (zgloszenia 800fd796 i 78e05d28, 15.11.2026).
    Pierwsze wywolanie po starcie rozgrzewa `warm_vertical_pools` z app.main.
    """
    key = (vertical, limit)
    hit = _VERTICAL_POOL_CACHE.get(key)
    if hit:
        if time.monotonic() - hit[0] >= _VERTICAL_POOL_TTL:
            _refresh_vertical_pool_async(key)
        return hit[1]
    return _store_vertical_pool(key, _load_vertical_pool(session, vertical, limit))


def _refresh_vertical_pool_async(key: tuple[str, int]) -> None:
    with _VERTICAL_POOL_LOCK:
        if key in _VERTICAL_POOL_REFRESHING:
            return
        _VERTICAL_POOL_REFRESHING.add(key)
    threading.Thread(target=_refresh_vertical_pool, args=(key,), daemon=True).start()


def _refresh_vertical_pool(key: tuple[str, int]) -> None:
    from app.db import session_scope

    try:
        with session_scope() as s:
            _store_vertical_pool(key, _load_vertical_pool(s, *key))
    except Exception as e:  # pragma: no cover - obronnie, zostaje stara pula
        log.warning("vertical pool %s: %s", key, e)
    finally:
        with _VERTICAL_POOL_LOCK:
            _VERTICAL_POOL_REFRESHING.discard(key)


def warm_vertical_pools() -> None:
    """Liczy pule wszystkich wertykalow w tle (start API)."""
    for vertical in verticals.VERTICALS:
        _refresh_vertical_pool_async((vertical, vertical_pool_limit()))


def _store_vertical_pool(key: tuple[str, int], ids: list[uuid.UUID]) -> list[uuid.UUID]:
    _VERTICAL_POOL_CACHE[key] = (time.monotonic(), ids)
    return ids


def _load_vertical_pool(session: Session, vertical: str, limit: int) -> list[uuid.UUID]:
    return list(
        session.execute(
            select(PlaybackSource.scene_id)
            .join(Scene, Scene.id == PlaybackSource.scene_id)
            .where(
                PlaybackSource.origin.in_(verticals.origins_for(vertical)),
                PlaybackSource.dead_at.is_(None),
            )
            .group_by(PlaybackSource.scene_id, Scene.created_at)
            .order_by(Scene.created_at.desc())
            .limit(limit)
        ).scalars()
    )


def _feed_after(created_at: datetime, release_date, scene_id: uuid.UUID):
    """Sceny za podana w porzadku feedu (created_at DESC, release_date DESC NULLS LAST, id DESC).

    Kursor zamiast OFFSET dla stron feedu za pula: OFFSET 800 kazal Postgresowi przejsc
    i odrzucic 800 scen z pelnymi filtrami, a w sekcji JAV (2% katalogu) dziesiatki tysiecy
    scen calego katalogu, ponad 90 s i statement timeout (GOON-D9, 26.11.2026). Osobny
    warunek `created_at <= granica` jest nadmiarowy wobec OR, ale tylko z nim indeks
    created_at zaczyna od granicy, bo z samego OR planer zakresu nie wyczyta.
    """
    if release_date is None:
        same_ts = and_(Scene.release_date.is_(None), Scene.id < scene_id)
    else:
        same_ts = or_(
            Scene.release_date < release_date,
            Scene.release_date.is_(None),
            and_(Scene.release_date == release_date, Scene.id < scene_id),
        )
    return and_(
        Scene.created_at <= created_at,
        or_(Scene.created_at < created_at, and_(Scene.created_at == created_at, same_ts)),
    )


def _scenes_in_order(session: Session, ids: list[uuid.UUID]) -> list[Scene]:
    """Pelne wiersze scen dla listy id, w kolejnosci tej listy."""
    if not ids:
        return []
    by_id = {s.id: s for s in session.execute(select(Scene).where(Scene.id.in_(ids))).scalars()}
    return [by_id[i] for i in ids if i in by_id]


def _uuid_param(ids: list[uuid.UUID]):
    """Lista uuid jako jeden parametr (tablica), nie osobny parametr na kazdy element."""
    return literal(ids, ARRAY(PG_UUID(as_uuid=True)))


def _scene_id_any(name: str, ids: list[uuid.UUID]):
    """`scenes.id = ANY(:name)`: lista id jako jeden parametr, tablica uuid."""
    return Scene.id == any_(bindparam(name, ids, type_=ARRAY(PG_UUID(as_uuid=True))))


def _split_csv(raw: str | None) -> list[str]:
    if not raw:
        return []
    return [s.strip() for s in raw.split(",") if s.strip()]


# ---- Współdzielone klauzule widoczności sceny ----------------------------------
# Definicja "co user widzi na liście" żyje TU i jest reużywana przez list_scenes ORAZ
# licznik "+N nowych" w app/api/favorites.py. Wcześniej favorites miał ręczną kopię tych
# klauzul (dryf: zmiana filtra listy nie trafiała do licznika → "+6 a nic nowego").


def live_playback_exists():
    """EXISTS: scena ma choć jeden żywy playback_source."""
    return exists(
        select(1).where(
            PlaybackSource.scene_id == Scene.id,
            PlaybackSource.dead_at.is_(None),
        )
    )


def hidden_origins_subquery(device_id: str):
    """SELECT origin z ukrytych stron urzadzenia (do IN / NOT IN)."""
    from app.models.hidden_site import HiddenSite

    return select(HiddenSite.origin).where(HiddenSite.device_id == device_id)


def _origin_hidden(device_id: str):
    """EXISTS: zrodlo (playback_sources z zewnetrznego zapytania) jest z ukrytej strony.

    Zamiast `origin [NOT] IN (SELECT origin FROM hidden_sites ...)`: NOT IN z podzapytaniem
    Postgres liczy jako SubPlan przy kazdym zrodle i nie zamieni go na anti join, a przy
    NULL daje NULL zamiast prawdy (tak juz chowalo sceny bez studia, 21.11.2026). Tu
    origin to klucz glowny hidden_sites, wiec wynik jest ten sam, plan prostszy.
    """
    from app.models.hidden_site import HiddenSite

    return exists(
        select(1).where(HiddenSite.device_id == device_id, HiddenSite.origin == PlaybackSource.origin)
    )


def blacklist_clauses(
    session: Session, device_id: str, *, sites: bool = True, live: bool = False
) -> list:
    """Klauzule blacklist device (performer/studio/tag) i ukrytych stron. [] gdy wszystko puste.

    `sites=False` przy jawnym wejsciu w konkretny serwis: ukrycie serwisu ma go zdjac z
    feedu i list, a nie oproznic jego wlasnej strony (zgloszenie 0597cd6d).

    `live=True`: wywolujacy i tak wymaga zywego zrodla, wiec lista zaczyna sie od tego
    warunku (nie dokladaj live_playback_exists osobno). Przy ukrytych stronach to jeden
    EXISTS "zywe zrodlo spoza ukrytych stron", ktory zastepuje oba warunki ponizej. Tamte
    planer liczyl jako hash wszystkich zrodel ukrytych serwisow (500 tys. wierszy, 1,7 s
    na kazde zapytanie u osoby z 9 ukrytymi stronami, 21.11.2026)."""
    kinds = _blacklist_kinds(session, device_id)
    hide_sites = sites and "site" in kinds
    out: list = []
    if live:
        out.append(
            exists(
                select(1).where(
                    PlaybackSource.scene_id == Scene.id,
                    PlaybackSource.dead_at.is_(None),
                    ~_origin_hidden(device_id),
                )
            )
            if hide_sites
            else live_playback_exists()
        )
    if not kinds:
        return out
    from app.models.blacklist import (
        BlacklistedPerformer,
        BlacklistedStudio,
        BlacklistedTag,
    )

    # Ukryte osoby i tagi najpierw jako lista id (jedno male zapytanie), w warunku jako
    # tablica. Przy zlaczeniu z blacklisted_tags planer zakladal ok. 1900 scen na tag i
    # czytal wszystkie sceny ukrytych tagow (10 tagow, milion wierszy scene_tags, 11,5 s
    # licznika "+N" w ulubionych u osoby z 9 ulubionymi aktorkami, GOON-AF, 21.11.2026).
    # Z tablica sprawdza tagi kazdej kandydujacej sceny po kluczu (scene_id, tag_id).
    if "performer" in kinds:
        perf_ids = list(
            session.scalars(
                select(BlacklistedPerformer.performer_id).where(BlacklistedPerformer.device_id == device_id)
            )
        )
        if perf_ids:
            sp = aliased(ScenePerformer)
            out.append(
                ~exists(
                    select(1)
                    .select_from(sp)
                    .where(sp.scene_id == Scene.id, sp.performer_id == any_(_uuid_param(perf_ids)))
                    .correlate(Scene)
                )
            )
    if "studio" in kinds:
        # Scena bez studia zostaje: samo NOT IN dawalo dla NULL wynik NULL i ukrycie
        # dowolnego studia chowalo wszystkie sceny bez studia (18% nowych scen, 46 urzadzen,
        # 21.11.2026).
        out.append(
            Scene.studio_id.is_(None)
            | ~Scene.studio_id.in_(
                select(BlacklistedStudio.studio_id).where(BlacklistedStudio.device_id == device_id)
            )
        )
    if "tag" in kinds:
        tag_ids = list(
            session.scalars(select(BlacklistedTag.tag_id).where(BlacklistedTag.device_id == device_id))
        )
        if tag_ids:
            st = aliased(SceneTag)
            out.append(
                ~exists(
                    select(1)
                    .select_from(st)
                    .where(st.scene_id == Scene.id, st.tag_id == any_(_uuid_param(tag_ids)))
                    .correlate(Scene)
                )
            )
    if "lgbt" in kinds:
        from app.content_filters import lgbt_clauses

        out.extend(lgbt_clauses(session))
    if hide_sites and not live:
        # Ukryta strona chowa scene tylko wtedy, gdy wszystkie jej zywe zrodla sa z ukrytych
        # stron: ta sama scena z innego serwisu dalej jest do obejrzenia. Sceny bez zywego
        # zrodla przepuszczamy, o nich decyduje filtr has_playback.
        out.append(
            ~(
                exists(
                    select(1).where(
                        PlaybackSource.scene_id == Scene.id,
                        PlaybackSource.dead_at.is_(None),
                        _origin_hidden(device_id),
                    )
                )
                & ~exists(
                    select(1).where(
                        PlaybackSource.scene_id == Scene.id,
                        PlaybackSource.dead_at.is_(None),
                        ~_origin_hidden(device_id),
                    )
                )
            )
        )
    return out


def _studio_sorted_select(base, inner_limit: int, studio_ids=None):
    """`sort=studio` bez globalnego sortu calego przefiltrowanego katalogu.

    Klucz sortu (`studios.name_normalized`) siedzi w DOLACZONEJ tabeli, wiec zaden indeks
    scen go nie zna. Planer robil wiec jedyne, co mogl: materializowal caly przefiltrowany
    katalog (ponad 2 mln wierszy) i sortowal go w calosci. Pomiar na produkcji 2026-09-16:
    strona 1 nie zdazyla sie policzyc w 5 minut, EXPLAIN pokazywal `Sort` nad `Hash Anti
    Join` bez szansy na urwanie po LIMIT.

    Odwracamy zapytanie: idziemy po studiach w kolejnosci nazwy (`ix_studios_name_normalized`)
    i dla kazdego dobieramy jego sceny z `ix_scenes_studio_effective_date_desc` (migracja
    0038). Zewnetrzny skan jest posortowany, wiec LIMIT urywa go po kilkunastu studiach:
    85 ms zamiast minut, i tak samo z waskim filtrem (tag „blowjob": 132 ms zamiast ponad
    minuty).

    `inner_limit` to offset+limit strony. Z JEDNEGO studia nigdy nie trzeba wiecej wierszy,
    niz liczy cala strona razem z offsetem, wiec ten LIMIT nie zmienia wyniku, a trzyma
    wewnetrzny skan przy ziemi dla gigantow w rodzaju Brazzers.

    `studio_ids` zawezaja SAM zewnetrzny skan, gdy user filtruje po studiach. Bez tego
    przy `?studio_slugs=vixen` skan szedl przez wszystkie 33 tys. studiow, dla kazdego
    pytajac o sceny, ktorych tam z definicji nie ma: 100 s na strone 1 (pomiar 2026-09-16).
    Warunek jest juz w `base` po stronie scen, tu tylko powtorzony po stronie studiow, wiec
    wynik sie nie zmienia.

    Sceny BEZ studia tu nie wchodza, ma je dobrac `_studio_sorted_rows`.
    """
    st = aliased(Studio, name="st")
    inner = (
        base.where(Scene.studio_id == st.id)
        .order_by(_effective_date_desc(), Scene.created_at.desc(), Scene.id.desc())
        .limit(literal_column(str(inner_limit)))
        .subquery()
        .lateral("sc")
    )
    scene = aliased(Scene, inner)
    outer = select(scene).select_from(st).join(inner, true())
    if studio_ids is not None:
        outer = outer.where(st.id.in_(studio_ids))
    # Dokladnie stary ORDER BY, tylko nazwa studia bierze sie teraz z zewnetrznego skanu.
    # NULLS LAST jest i tak domyslne dla ASC, wiec `ix_studios_name_normalized` wystarcza.
    return outer.order_by(
        st.name_normalized.asc().nullslast(),
        func.coalesce(
            inner.c.release_date,
            func.cast(func.timezone("UTC", inner.c.created_at), Date),
        ).desc(),
        inner.c.created_at.desc(),
        inner.c.id.desc(),
    )


def _studio_sorted_rows(
    session: Session, base, off: int, want: int, studio_ids=None
) -> list[Scene]:
    """Strona `sort=studio`: sceny studiow po nazwie, a za nimi sceny bez studia."""
    rows = list(
        session.execute(
            _studio_sorted_select(base, off + want, studio_ids)
            .offset(literal_column(str(off)))
            .limit(literal_column(str(want)))
        )
        .scalars()
        .all()
    )
    if len(rows) >= want or studio_ids is not None:
        # Filtr po studiach: scena bez studia i tak by go nie przeszla, wiec ogon odpada.
        return rows

    # Lista studiow sie skonczyla, wiec dobieramy ogon: sceny bez studia. W starym ORDER BY
    # siedzialy na koncu przez NULLS LAST i tak zostaje. W glownym feedzie zaczynaja sie
    # dopiero po ponad 400 tys. wierszy, czyli praktycznie nikt tam nie dojdzie, ale przy
    # waskim filtrze studia koncza sie szybko i bez tego ogona sort=studio chowalby wszystko,
    # co studia nie ma (to 62% katalogu).
    if off == 0 or rows:
        with_studio = off + len(rows)
    else:
        # Offset przeskoczyl cala czesc studiowa, wiec nie wiemy, ile jej bylo. Liczymy,
        # ale nie wiecej niz do konca zadanej strony.
        with_studio = session.execute(
            select(func.count()).select_from(
                _studio_sorted_select(base, off + want, studio_ids)
                .limit(literal_column(str(off + want)))
                .subquery()
            )
        ).scalar_one()
    rows.extend(
        session.execute(
            base.where(Scene.studio_id.is_(None))
            .order_by(_effective_date_desc(), Scene.created_at.desc(), Scene.id.desc())
            .offset(literal_column(str(max(0, off - with_studio))))
            .limit(literal_column(str(want - len(rows))))
        )
        .scalars()
        .all()
    )
    return rows


def stub_exclusion_clause():
    """Odsiew stub-scen: tube-only bez release_date AND bez canonical (TPDB/StashDB) AND
    bez performera. NOT stub gdy ma release_date OR canonical OR performera.

    KOLEJNOSC CZLONOW OR MA ZNACZENIE i jest tu celowa, od najtanszego do najdrozszego.
    Postgres liczy OR po kolei i przerywa na pierwszym trafieniu, a sam czlonow nie
    przestawia. `release_date IS NOT NULL` idzie pierwszy, bo czyta tylko wiersz sceny.
    Kanon jest ostatni, bo to jedyny czlon z JOIN-em (`sources`).

    Pomiar na produkcji 2026-09-16, sort=title + origin=hqporner, strona 5 (najgorszy
    przypadek, 33 590 kandydatow): czlon "ma kanon" liczony 5146 razy zamiast 16 191, bo
    "ma performera" odsiewa go wczesniej. Z indeksem z migracji 0041 spadly przy tym
    odczyty z heapu `scene_external_refs`, 16 191 -> 1241.

    Zysk jest skromny i widac go tylko tam, gdzie kandydatow sa dziesiatki tysiecy: cale
    zapytanie czyta 251 tys. blokow zamiast 294 tys. (-15%), a czas na rozgrzanym cache to
    305 ms zamiast 371 ms (mediana z 3 rund z rotowana kolejnoscia). Na glownym feedzie
    czlon "ma kanon" wykonuje sie kilka razy na strone, wiec tam zmiana nie robi nic.
    """
    has_performer = exists(select(1).where(ScenePerformer.scene_id == Scene.id))
    canonical_exists = exists(
        select(1)
        .select_from(SceneExternalRef)
        .join(Source, Source.id == SceneExternalRef.source_id)
        .where(SceneExternalRef.scene_id == Scene.id)
        .where(Source.kind.in_([SourceKind.tpdb, SourceKind.stashdb]))
    )
    return Scene.release_date.is_not(None) | has_performer | canonical_exists


@router.get("", response_model=SceneListOut)
def list_scenes(
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
    q: str | None = Query(default=None, description="Wyszukiwanie po title_normalized (trgm)"),
    studio_slug: str | None = Query(default=None, description="DEPRECATED — użyj studio_slugs"),
    studio_slugs: str | None = Query(
        default=None, description="Comma-separated studio slugs (OR)"
    ),
    tags: str | None = Query(
        default=None,
        description="Comma-separated tag slugs (AND — scena musi mieć wszystkie wybrane tagi)",
    ),
    performer_ids: str | None = Query(
        default=None,
        description="Comma-separated performer UUIDs (AND — scena musi mieć wszystkich wybranych performerów)",
    ),
    has_playback: bool | None = Query(
        default=None, description="True: tylko sceny z ≥1 playback_source"
    ),
    min_duration_sec: int | None = Query(default=None, ge=0),
    max_duration_sec: int | None = Query(default=None, ge=0),
    hide_short_sec: int | None = Query(
        default=None, ge=60, le=3600,
        description="Ukryj sceny krotsze niz N s, ale zostaw te o nieznanej dlugosci.",
    ),
    # le: bardzo duza liczba dni dawala blad daty (500) zamiast pustego filtra.
    released_within_days: int | None = Query(
        default=None, ge=1, le=36500,
        description="Tylko sceny released w ostatnich N dniach",
    ),
    min_quality_p: int | None = Query(
        default=None, ge=1,
        description=(
            "Minimum quality (pixele wysokości — 2160 = 4K, 1080 = FullHD). Filtruje "
            "po PlaybackSource.quality (string typu '720p' / '1080p Full HD')."
        ),
    ),
    origin: str | None = Query(
        default=None,
        description=(
            "Filtruj po playback origin (np. 'tube:hqpornercom'). Substring match — "
            "'hqporner' złapie tube:hqpornercom. Diagnostyka per-hoster."
        ),
    ),
    include_stubs: bool = Query(
        default=False,
        description=(
            "False (default): ukrywa sceny-szkielety bez release_date, < 10min, "
            "z jedynym playback z hqporner (~7-min Brazzers trailer clipy zalewają katalog)."
        ),
    ),
    vertical: str | None = Query(
        default=None,
        description=(
            "Wertykał do pokazania: 'jav' albo 'animation'. Brak → główny feed, "
            "czyli WSZYSTKIE wertykały wykluczone. Zastępuje starsze `jav=true`, "
            "które zostaje dla instalacji sprzed sierpnia 2026."
        ),
    ),
    jav: bool = Query(
        default=False,
        description=(
            "False (default): ukrywa sceny JAV (osobny vertical). True: TYLKO sceny JAV. "
            "JAV to osobna sekcja w apce, nie zalewa głównego feedu (origin javflix/javguru/vjav/supjav)."
        ),
    ),
    sort: str = Query(
        default="created_at",
        description="created_at|release_date|title|studio|random|duration_desc|duration_asc",
    ),
    seed: str | None = Query(
        default=None,
        max_length=64,
        description="Dla sort=random: ten sam seed daje ten sam porzadek na kolejnych stronach.",
    ),
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=50, ge=1, le=200),
) -> SceneListOut:
    if sort not in _VALID_SORTS:
        raise HTTPException(status_code=400, detail=f"sort must be one of {sorted(_VALID_SORTS)}")

    base = select(Scene)

    if q:
        base = base.where(Scene.title_normalized.ilike(f"%{q.lower()}%"))

    # Cap rozmiarów filtrów. Bez tego pojedynczy request z setkami studio_slugs +
    # dziesiątkami tagów (każdy tag = osobny correlated EXISTS) + ILIKE budował zapytanie,
    # które OOM-killer ubijał → PG crash-recovery = ~1s globalnej przerwy (GOON-1M,
    # 2026-06-26: 194 studios + 23 tagi). Realny UI nigdy nie wysyła tylu. 422 zamiast
    # wywalania bazy. Limity hojne (>> normalne użycie), ale ograniczają złożoność query.
    _MAX_STUDIOS, _MAX_TAGS, _MAX_PERFORMERS = 50, 15, 15

    studio_slug_list = _split_csv(studio_slugs)
    if studio_slug:
        studio_slug_list.append(studio_slug)
    if len(studio_slug_list) > _MAX_STUDIOS:
        raise HTTPException(status_code=422, detail=f"too many studio filters (max {_MAX_STUDIOS})")
    if studio_slug_list:
        base = base.where(
            Scene.studio_id.in_(
                select(Studio.id).where(Studio.slug.in_(studio_slug_list))
            )
        )

    # Filtr zapisany w apce przed scaleniem synonimow ma stary slug; nieznany slug dalby
    # zero scen (app/normalize/tag_synonyms.py, 18.11.2026).
    from app.normalize.tag_synonyms import canonical_tag_slug

    tag_slug_list = list(dict.fromkeys(canonical_tag_slug(t) for t in _split_csv(tags)))
    if len(tag_slug_list) > _MAX_TAGS:
        raise HTTPException(status_code=422, detail=f"too many tag filters (max {_MAX_TAGS})")
    # AND między tagami: scena musi mieć WSZYSTKIE zaznaczone tagi. Każdy slug → osobny
    # exists(), zaznaczanie kolejnych filtrów zawęża wyniki, jak intuicja użytkownika.
    #
    # PERF (2026-06-07): resolvujemy slug→tag_id w aplikacji i filtrujemy po LITERALNYM
    # tag_id (NIE JOIN po Tag.slug). Z literałem planner zna kardynalność tagu ze
    # statystyk (MCV) → dla popularnych tagów (blowjob ~273k scen) wybiera index-walk po
    # ix_scenes_created_at_desc zamiast materializować wszystkie scene_tags. Slug-JOIN
    # ukrywał tag_id przed plannerem → używał średniej (8.4M/11541≈726) → zły plan
    # (4-12s). Z literałem: ~20ms. Zob. też _build... light mode.
    # Sort od najnowszych z filtrem tagu: jeden tag zamiast EXISTS dolaczamy jako wiersz
    # scene_tags i sortujemy po jego `sort_date` (galaz sort == "release_date"). Przy kilku
    # tagach dolaczamy NAJRZADSZY, bo spacer po indeksie konczy sie najpozniej na jego
    # ostatniej scenie; reszta zostaje jako EXISTS. rough-sex + anal: 7,4 s na zimnym cache
    # po starej sciezce (2026-09-18).
    tag_sort_id: uuid.UUID | None = None
    if tag_slug_list:
        tag_rows = session.execute(
            select(Tag.slug, Tag.id, Tag.scene_count).where(Tag.slug.in_(tag_slug_list))
        ).all()
        id_by_slug = {slug: tid for slug, tid, _ in tag_rows}
        if sort == "release_date" and tag_rows:
            smallest = min(tag_rows, key=lambda r: r[2] or 0)
            tag_sort_id = smallest[1]
            # Ekran serwisu z tagiem: idziemy po mniejszej stronie. Gdy serwis ma mniej scen
            # niz najmniejszy tag, przejscie po indeksie tagu przez caly katalog szukalo
            # rzadkich scen serwisu (fullmovies 53 tys. + blowjob 555 tys.: 2-17 s,
            # zgloszenie 80da1ce7). Wtedy sort po indeksie serwisu (origin_sort nizej), a tag
            # jako zwykly filtr: blowjob 36 ms, rzadki tag z przejsciem calego serwisu ~0,1 s.
            if origin and ":" in origin and not q:
                from app.models.source_stats import SourceStats

                origin_scenes = session.execute(
                    select(SourceStats.scenes).where(SourceStats.origin == origin)
                ).scalar()
                if origin_scenes and origin_scenes < (smallest[2] or 0):
                    tag_sort_id = None
        for slug in tag_slug_list:
            tag_id = id_by_slug.get(slug)
            if tag_id is None:
                base = base.where(false())  # nieznany slug → brak wyników
                break
            if tag_id == tag_sort_id:
                continue
            base = base.where(
                exists(
                    select(1)
                    .select_from(SceneTag)
                    .where(SceneTag.scene_id == Scene.id, SceneTag.tag_id == tag_id)
                )
            )

    perf_id_strings = _split_csv(performer_ids)
    if len(perf_id_strings) > _MAX_PERFORMERS:
        raise HTTPException(status_code=422, detail=f"too many performer filters (max {_MAX_PERFORMERS})")
    if perf_id_strings:
        try:
            perf_ids = [uuid.UUID(s) for s in perf_id_strings]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=f"invalid performer UUID: {e}") from e
        # AND między performerami (analogicznie do tagów).
        for pid in perf_ids:
            base = base.where(
                exists(
                    select(1)
                    .select_from(ScenePerformer)
                    .where(
                        ScenePerformer.scene_id == Scene.id,
                        ScenePerformer.performer_id == pid,
                    )
                )
            )

    live_in_blacklist = False
    if has_playback is True:
        # Przy filtrze originu ta klauzula jest nadmiarowa: `origin` nizej sam wymaga
        # zrodla z `dead_at IS NULL`, wiec scena, ktora go przechodzi, ma z definicji zywy
        # playback. Kosztowala natomiast kolejna sonde `playback_sources` na KAZDYM
        # kandydacie, a przy waskim originie kandydatow sa dziesiatki tysiecy.
        # Bez originu warunek dokleja blacklist_clauses(live=True) nizej: przy ukrytych
        # stronach od razu jako zywe zrodlo spoza nich.
        live_in_blacklist = not origin
    elif has_playback is False:
        # `has_playback=false` RAZEM z filtrem originu to warunek sprzeczny: origin wymaga
        # zrodla z `dead_at IS NULL`, a `has_playback=false` zabrania takiego zrodla. Wynik
        # jest pusty z definicji, ale Postgres i tak przemielal caly katalog, zeby to
        # stwierdzic: 148 s na produkcji (pomiar 2026-09-16). Zwieramy od razu.
        base = base.where(false() if origin else ~live_playback_exists())

    # Ekran serwisu od najnowszych: sceny serwisu bierzemy wprost z indeksu
    # ix_playback_sources_origin_sort (data sortu powielona w zrodle, migracje 0048/0049)
    # zamiast szukac ich w calym katalogu po dacie. Wtedy JOIN w galezi sortu zastepuje
    # ponizszy EXISTS. Z fraza albo tagiem zostaja dotychczasowe sciezki.
    origin_sort = bool(
        sort == "release_date" and origin and ":" in origin and tag_sort_id is None and not q
    )
    if origin and not origin_sort:
        # Pelny origin z ekranu strony ('tube:hdporngg') porownujemy wprost: rownosc idzie
        # po ix_playback_sources_origin_live, a ILIKE '%...%' przeszukiwal kazde zrodlo
        # kazdej kandydujacej sceny (wyszukiwanie w obrebie strony 4,6 s, Sentry Slow DB
        # Query 2026-09-15). Krotka forma z filtra ('hqporner') zostaje substringiem.
        origin_clause = (
            PlaybackSource.origin == origin
            if ":" in origin
            else PlaybackSource.origin.ilike(f"%{origin}%")
        )
        base = base.where(
            exists(
                select(1).where(
                    PlaybackSource.scene_id == Scene.id,
                    PlaybackSource.dead_at.is_(None),
                    origin_clause,
                )
            )
        )

    # Brama wertykałów: domyślnie WSZYSTKIE wykluczone z głównego feedu, `?vertical=X`
    # → TYLKO ten wertykał. ALE gdy user browse'uje KONKRETNY origin (Sites → javflix/
    # vjav/hentaigasm → SiteScenes), bramy nie stosujemy, bo jawnie chce ten origin
    # (regresja "No videos" na stronach JAV, bug-report 2026-07-19). Brama dotyczy tylko
    # głównego feedu (origin=None).
    wanted = vertical if vertical in verticals.VERTICALS else ("jav" if jav else None)
    if wanted:
        base = base.where(_vertical_source_exists(wanted))
    elif origin is None:
        base = base.where(~_vertical_source_exists())

    # Blacklisty device (performer/studio/tag), globalne wykluczenia, współdzielone z
    # licznikiem +N ulubionych. Puste blacklisty → [] (typowy single-user, zero kosztu).
    for _bl_clause in blacklist_clauses(
        session, device_id, sites=origin is None, live=live_in_blacklist
    ):
        base = base.where(_bl_clause)

    # `min_duration_sec=0` znaczy "bez progu", a NIE `duration_sec >= 0`. To rozroznienie
    # jest tu istotne, bo w SQL NULL nie przechodzi ZADNEGO porownania: przy `>= 0` scena
    # o NIEZNANEJ dlugosci wypadala tak samo jak dziesieciosekundowy smiec. Dla serwisow,
    # ktore dlugosci nie podaja w ogole (hentaimama, javflix, supjav, hentaigasm,
    # hentaiplay, xanimeporn maja 100% NULL), lista wychodzila PUSTA, mimo ze wejscie w
    # konkretny serwis jest jawna prosba usera o jego zawartosc. Prog > 0 dalej odcina
    # NULL-e swiadomie, bo tam filtrujemy smieci w glownym feedzie.
    if min_duration_sec:
        base = base.where(Scene.duration_sec >= min_duration_sec)
    if max_duration_sec is not None:
        base = base.where(Scene.duration_sec <= max_duration_sec)

    if released_within_days is not None:
        from datetime import date, timedelta
        cutoff = date.today() - timedelta(days=released_within_days)
        base = base.where(Scene.release_date >= cutoff)

    if min_quality_p is not None:
        # Skalarny filtr po zdenormalizowanej kolumnie. Wcześniejsze podejścia (EXISTS
        # na playback_sources, potem JOIN z DISTINCT) dawały 32-52 s na produkcji, bo
        # planer i tak przechodził `scenes` po `created_at` scena po scenie. Pomiary
        # i uzasadnienie: migracja 0029_scenes_max_quality.
        #
        # NULL (93,5% katalogu) NIE przechodzi, i tak ma być: filtr obiecuje jakość
        # potwierdzoną, a nie zgadywaną. UI mówi o tym wprost pod przełącznikiem.
        base = base.where(Scene.max_quality_p >= min_quality_p)

    if not include_stubs and not origin:
        # Stub scene heuristic (współdzielona z licznikiem +N ulubionych): tube-only scena
        # bez release_date AND bez canonical (TPDB/StashDB) AND bez performera. Continuous
        # worker dodaje ScenePerformer (search-by-name), więc per-performer wynik nie jest
        # stubem. Filtruje anonymous tube-only sceny z newUrl/categories ingestu.
        # Strona serwisu (origin) pokazuje wszystko z tego serwisu: fpo nie podaje obsady,
        # wiec 70% jego scen bylo stubami i znikalo z jego strony i z szukania w nim
        # (zgloszenia f7ff1476, 1100d9e2, 2026-10-28; porntrex 65%).
        base = base.where(stub_exclusion_clause())

    # Klipy na stronie osoby i studia (zgloszenia 18441641, 50030e53, 5.11.2026): 20% scen osob
    # z kanonem trwa ponizej 10 min, a tylko co dziesiata z nich jest w TPDB/StashDB; reszta to
    # skroty studiow z xhamster, xnxx i xvideos. Scena bez dlugosci zostaje (w SQL NULL nie
    # przeszedlby progu, patrz min_duration_sec). Liczymy ukryte tylko na pierwszej stronie.
    hidden_short: int | None = None
    if hide_short_sec:
        if page == 1:
            hidden_short = session.execute(
                select(func.count()).select_from(
                    base.where(Scene.duration_sec < hide_short_sec)
                    .limit(literal_column("10000"))
                    .subquery()
                )
            ).scalar_one()
        base = base.where(or_(Scene.duration_sec.is_(None), Scene.duration_sec >= hide_short_sec))

    # Glowny feed "newest ingest" bez zawezen: bez scen z dociagania archiwum (backfill).
    # deep-crawl tubepornclassic dokladal 7,9 tys. scen z lat 2016-2018 dziennie, a xhamster,
    # xnxx, xvideos i sxyprn kolejne 3,3 tys., wszystkie z dzisiejszym created_at, wiec
    # zajmowaly caly szczyt listy (zgloszenie 2026-09-19: "glownie theclassicporn i eporner").
    # Z filtrem (szukanie, tag, obsada, studio, strona) i w sekcjach JAV/Anime zostaja, bo
    # tam user chce wszystkiego z danego zakresu, a nie przegladu nowosci.
    # Limit udzialu jednego zrodla (_diverse_feed): glowny feed i sekcje JAV/Anime. W Anime
    # rule34video dokladalo 370 scen tygodniowo, naughtymachinima 98, a cztery pozostale
    # serwisy razem 22, wiec pierwsze strony byly prawie wylacznie z dwoch stron (2026-10-26).
    _diverse_feed = sort == "created_at" and not (
        q or tag_slug_list or perf_id_strings or studio_slug_list or origin
    )
    if _diverse_feed and vertical is None and not jav:
        base = base.where(Scene.backfill.is_(False))

    _is_pure_default = (
        not include_stubs and not q and not studio_slug_list and not tag_slug_list
        and not perf_id_strings and origin is None and has_playback is None
        and not min_duration_sec
        and max_duration_sec is None and released_within_days is None
        and min_quality_p is None and not jav and vertical is None
    )
    # Count strategy:
    #  - PURE default: cached pełny licznik katalogu (TTL 10 min).
    #  - FILTROWANE: NIE liczymy dokładnie. Bounded-count nad EXISTS-filtrami był
    #    dominującym kosztem (~4s na has_playback / min_duration / duży tag) i plan
    #    był NIESTABILNY (literal LIMIT + count-nad-PK pomogły w części przypadków,
    #    ale planer i tak czasem skanuje cały zbiór zamiast urwać). Mobile paginuje
    #    po `has_more` (per_page+1 fetch), NIE po `total`, `total` to tylko licznik
    #    "N+" w UI. Wyprowadzamy go z has_more PO fetchu (patrz niżej): dolna granica
    #    + flaga "jest więcej". Eliminuje cały koszt count z każdej filtrowanej listy.
    total_capped = False
    total: int | None = _default_scene_count(session) if _is_pure_default else None

    # Czy lista jest juz zawezona filtrem. Rozstrzyga o sposobie losowania (patrz nizej):
    # wertykalu i has_playback tu nie liczymy, bo to sa polowy katalogu, nie zawezenie.
    _random_narrow = bool(
        q
        or tag_slug_list
        or perf_id_strings
        or studio_slug_list
        or origin
        or min_quality_p is not None
        or released_within_days is not None
        or max_duration_sec is not None
    )

    # Offset i rozmiar pobrania sa potrzebne juz przy budowie sortu: `sort=studio` musi
    # wiedziec, ile wierszy moze potrzebowac z jednego studia (patrz _studio_sorted_select).
    _off = (page - 1) * per_page
    _want = per_page + 1
    studio_rows: list[Scene] | None = None

    # Sort: KAŻDY tryb kończy się `Scene.id.desc()`, unikalny PK jako ostateczny
    # tie-break. Bez tego przy OFFSET-paginacji sceny z IDENTYCZNYM created_at (masowy
    # ingest = ten sam timestamp co do sekundy) i release_date mają NIEustalony porządek,
    # więc kolejne strony nakładają się na siebie → feed "powtarza się" przy scrollu
    # (report 304c9258). created_at desc dalej pierwszy, więc index-walk zostaje.
    # Bez filtra "tylko z odtwarzaniem" lista po dacie premiery zaczynala sie od zapowiedzi
    # z TPDB/StashDB z data w przyszlosci, bez zadnego zrodla; co tydzien dochodza nowe, wiec
    # gora listy wygladala na "te same zepsute filmy od miesiaca" (zgloszenie 1907be30,
    # 14.11.2026). Niewydanych i niegrywalnych nie pokazujemy; grywalne zostaja.
    hide_unreleased = sort == "release_date" and has_playback is not True and not origin
    if hide_unreleased:
        today = datetime.now(timezone.utc).date()
    if sort == "release_date":
        # Data premiery LUB, gdy jej nie ma, data trafienia do katalogu. Czyste
        # `release_date DESC NULLS LAST` chowalo swiezosc, bo tuby daty premiery zwykle
        # NIE podaja: xhamster 99,2% scen bez daty, xnxx 97,7%, porntrex 95,8%, hqporner
        # 93,5%, sxyprn 85,7%. Wszystkie NULL-e ladowaly za datowanymi, wiec 82 z 91 scen
        # dodanych w hqporner przez tydzien siedzialo za 3,4 tys. starszych pozycji i
        # user widzial "brak nowych scen" (zgloszenie 1df50de3), mimo ze ingest dzialal.
        # Sceny z prawdziwa data (kanon z TPDB/StashDB) sortuja sie jak dotad.
        # Wyrazenie musi byc IMMUTABLE, zeby weszlo do indeksu: `created_at::date` zalezy
        # od strefy sesji, stad jawne AT TIME ZONE 'UTC'. Indeks:
        # ix_scenes_effective_date_desc (migracja 0033).
        if tag_sort_id is not None:
            # Z filtrem tagu ta sama data siedzi w scene_tags.sort_date (wyzwalacz,
            # migracja 0042) i idzie po ix_scene_tags_tag_sort (0043): od najnowszej sceny
            # tagu, koniec po LIMIT. Po samym `scenes` Postgres sprawdzal tag scena po scenie
            # od najnowszej w calym katalogu i przy tagach rzedu 40-60 tys. scen (`rough-sex`)
            # przegladal 46 tys. scen na jedna strone: 7-15 s na zimnym cache (GOON-64).
            # W obrebie jednego dnia kolejnosc po id, nie po created_at: indeks jest
            # wezszy, a stronicowanie i tak stabilne.
            # Alias, bo przy kilku tagach EXISTS po scene_tags skorelowalby sie z tym JOIN-em.
            st = aliased(SceneTag)
            tagged = base.join(st, and_(st.scene_id == Scene.id, st.tag_id == tag_sort_id))
            if hide_unreleased:
                tagged = tagged.where(or_(st.sort_date <= today, live_playback_exists()))
            ordered = tagged.order_by(st.sort_date.desc(), st.scene_id.desc())
        elif origin_sort:
            # Scena moze miec dwa zywe zrodla z tego samego serwisu (190 tys. par), a oba
            # niosa te sama date, wiec DISTINCT ON zgodny z porzadkiem indeksu zbija je w
            # jeden wiersz bez sortowania: skan dalej konczy sie po LIMIT. Pomiar i
            # uzasadnienie w migracji 0048 (perverzija 13,7 s na zimnym cache).
            ps_sort = (
                select(PlaybackSource.scene_id, PlaybackSource.sort_date)
                .where(PlaybackSource.origin == origin, PlaybackSource.dead_at.is_(None))
                .distinct(PlaybackSource.sort_date, PlaybackSource.scene_id)
                .order_by(PlaybackSource.sort_date.desc(), PlaybackSource.scene_id.desc())
                .subquery("origin_sort")
            )
            ordered = base.join(ps_sort, ps_sort.c.scene_id == Scene.id).order_by(
                ps_sort.c.sort_date.desc(), ps_sort.c.scene_id.desc()
            )
        else:
            dated = base
            if hide_unreleased:
                dated = dated.where(or_(_effective_date() <= today, live_playback_exists()))
            ordered = dated.order_by(
                _effective_date_desc(), Scene.created_at.desc(), Scene.id.desc()
            )
    elif sort == "title":
        # Cale ORDER BY (razem z tie-breakami) pokrywa ix_scenes_title_created_id_desc
        # (migracja 0039). Wczesniejszy indeks na samym `title_normalized` zostawial
        # Postgresowi Incremental Sort, a ten przed oddaniem czegokolwiek MUSI zebrac caly
        # kubelek scen o tym samym tytule: na stronie 1 glownego feedu ciagnal 1084 wiersze
        # zamiast 51 (709 ms), a z filtrem taga szedl w minuty. Z pelnym indeksem wezla
        # sortu nie ma wcale, skan urywa sie na 51. wierszu (5-12 ms). Stary indeks byl
        # prefiksem nowego, wiec 0040 go kasuje.
        ordered = base.order_by(
            Scene.title_normalized.asc(), Scene.created_at.desc(), Scene.id.desc()
        )
    elif sort == "studio" and q and _rare_title_phrase(q, lambda: _title_sample(session)):
        # Rzadka fraza: trafien jest malo, wiec zwykly JOIN ze studiami i sort samych
        # trafien (trigramy) zamiast przejscia po studiach, ktore szukaloby ich w kazdym
        # studiu z osobna ("sunny leone" 15 min -> 0,37 s, "savannah" 20 s -> 0,88 s).
        # Ten sam porzadek: studia po nazwie, w studiu najswiezsze, bez studia na koncu.
        sst = aliased(Studio, name="sort_studio")
        ordered = base.outerjoin(sst, sst.id == Scene.studio_id).order_by(
            sst.name_normalized.asc().nullslast(),
            _effective_date_desc(),
            Scene.created_at.desc(),
            Scene.id.desc(),
        )
    elif sort == "studio":
        # Sceny bez studio na końcu; w obrębie studio, najświeższe pierwsze. Fetch idzie
        # osobna sciezka (LATERAL po studiach), bo jeden SELECT z LEFT JOIN nie da sie tu
        # urwac po LIMIT: uzasadnienie i pomiary w _studio_sorted_select.
        ordered = None
        studio_rows = _studio_sorted_rows(
            session,
            base,
            _off,
            _want,
            studio_ids=(
                select(Studio.id).where(Studio.slug.in_(studio_slug_list))
                if studio_slug_list
                else None
            ),
        )
    elif sort in ("duration_desc", "duration_asc"):
        # Najdluzsze / najkrotsze (zgloszenie ae6a045b). Sceny bez dlugosci odpadaja,
        # dzieki czemu jeden indeks (duration_sec, created_at, id) WHERE duration_sec
        # IS NOT NULL obsluguje oba kierunki skanem w przod i w tyl (migracja 0035).
        dur = Scene.duration_sec.desc() if sort == "duration_desc" else Scene.duration_sec.asc()
        created = Scene.created_at.desc() if sort == "duration_desc" else Scene.created_at.asc()
        ident = Scene.id.desc() if sort == "duration_desc" else Scene.id.asc()
        # Gorny limit 10 h: tuby raportuja czasem absurdy (rekord 130 h), ktore
        # zasmiecalyby szczyt listy „najdluzsze".
        ordered = (
            base.where(Scene.duration_sec.isnot(None), Scene.duration_sec <= 36000)
            .order_by(dur, created, ident)
        )
    elif sort == "random":
        # Losowo bez sortowania milionow wierszy: id to losowy UUID, wiec porzadek po id
        # od losowego punktu startu JEST losowy i idzie po indeksie PK. Punkt startu
        # wynika z seeda (md5 -> uuid), wiec paginacja jest stabilna, a nowy seed
        # (pull-to-refresh w apce) daje nowe rozdanie. Za koncem zakresu lista sie konczy.
        seed_value = seed or uuid.uuid4().hex
        start = uuid.UUID(hashlib.md5(seed_value.encode("utf-8")).hexdigest())
        if _random_narrow:
            # Z filtrem (szukanie, tag, obsada, studio, strona, jakosc) okno po PK nie ma
            # sensu: 2000 kolejnych id to 0,05% katalogu, wiec wyszukiwanie w losowej
            # kolejnosci pokazywalo garstke wynikow zamiast wszystkich (zgloszenie z apki
            # 2026-09-16). Filtr sam zawezą zbior, wiec bierzemy pule jego wynikow i
            # tasujemy JA: md5(id + seed) daje ten sam porzadek na kolejnych stronach,
            # a nowy seed nowe rozdanie. Pula jest ograniczona, bo szeroki tag to setki
            # tysiecy scen, a pelne sortowanie takiego zbioru trwaloby sekundy; przy
            # typowym wyszukiwaniu (setki wynikow) pula obejmuje wszystko.
            pool = base.limit(literal_column(str(_RANDOM_POOL))).subquery()
            ordered = (
                select(Scene)
                .join(pool, Scene.id == pool.c.id)
                .order_by(func.md5(func.concat(Scene.id, seed_value)))
            )
        else:
            # Okno kandydatow po PK z LIMIT, a filtry (EXISTS/NOT EXISTS) dopiero na nim.
            # Bez okna planer robil Merge Anti Join z indeksem playback_sources po scene_id
            # i przechodzil 2,3 mln wierszy (7,6 s), bo ORDER BY id pasowal do obu indeksow.
            # Z oknem 2000 id to nested loop po kilkudziesieciu wierszach (pomiar 2026-09-14).
            # Okno rosnie ze strona, zeby glebsze strony mialy z czego wybierac. Sekcje
            # wertykalne (JAV, Anime) to ~2% katalogu, wiec dostaja 4x szersze okno; z 2000
            # id JAV wyciagal 27 scen i druga strona bylaby pusta. Szersze okno dla wszystkich
            # nie wchodzi w gre: z filtrem tagu 6000 id to 2,7 s (probe scene_tags per scena).
            base_window = 8000 if (vertical or jav) else 2000
            # Gorna granica: okno roslo z numerem strony bez konca, a strona 10 000 czytala
            # prawie cala tabele scen (przeglad kodu 2.11.2026).
            window = min(max(base_window, page * per_page * 4), 40_000)
            # Okno jako zakres id na samej tabeli scen (warunek indeksu pk_scenes), nie
            # IN (podzapytanie z LIMIT). Z filtrem lgbt zapytanie ma wiecej zlaczen (EXISTS)
            # niz join_collapse_limit i IN z konca WHERE planer dolaczal na samym koncu:
            # szedl po scenach od poczatku zakresu UUID do punktu startu (120 s i statement
            # timeout, GOON-4S, 20.11.2026; z zakresem 0,4 s).
            window_end = (
                select(Scene.id)
                .where(Scene.id > start)
                .order_by(Scene.id.asc())
                .offset(window - 1)
                .limit(1)
                .scalar_subquery()
            )
            ordered = base.where(
                Scene.id > start,
                Scene.id <= func.coalesce(window_end, literal(_MAX_UUID, PG_UUID(as_uuid=True))),
            ).order_by(Scene.id.asc())
    else:  # created_at
        ordered = base.order_by(
            Scene.created_at.desc(), Scene.release_date.desc().nullslast(), Scene.id.desc()
        )

    # Fetch per_page+1, obecność (per_page+1)-szego wiersza = jest kolejna strona.
    # To źródło prawdy dla paginacji (mobile getNextPageParam), niezależne od bounded
    # `total`. Nadmiarowy wiersz odcinamy przed serializacją.
    # LIMIT/OFFSET literalne (NIE bound-param), patrz wyżej: sparametryzowany LIMIT
    # psuje early-termination i przy filtrach EXISTS planer robi gather-all+sort (sekundy)
    # zamiast limit-aware index-walk po `ix_scenes_created_at_desc`. page/per_page to
    # walidowane inty (Query ge=1, le=200), więc literal_column jest bezpieczne.
    if _diverse_feed:
        # Kandydatki (id + zrodlo) w kolejnosci czasu, ulozone przez _diversify_pages. Pula
        # ma STALA wielkosc (2x tyle, ile stron ukladamy), bo inaczej kazda strona liczylaby
        # uklad z innej puli i sceny przeskakiwalyby miedzy stronami. Pelne wiersze ladujemy
        # tylko dla zwracanej strony.
        cand_n = _FEED_DIVERSE_PAGES * per_page * 2
        origin_col = (
            select(func.min(PlaybackSource.origin))
            .where(PlaybackSource.scene_id == Scene.id, PlaybackSource.dead_at.is_(None))
            .correlate(Scene)
            .scalar_subquery()
        )
        pool = ordered
        pool_full = False
        if wanted:
            # Zapas x2 na sceny odciete filtrami (stuby, blacklisty).
            pool_ids = _vertical_recent_ids(session, wanted, vertical_pool_limit(per_page))
            pool_full = len(pool_ids) >= cand_n * 2
            pool = ordered.where(_scene_id_any("vertical_pool", pool_ids))
        cand = session.execute(
            pool.with_only_columns(
                Scene.id, origin_col, Scene.created_at, Scene.release_date
            ).limit(literal_column(str(cand_n)))
        ).all()
        feed_pages = _diversify_pages([(r[0], r[1] or "") for r in cand], per_page, _FEED_MAX_SHARE)
        if page <= _FEED_DIVERSE_PAGES:
            page_ids = feed_pages[page - 1] if page <= len(feed_pages) else []
            # Pusta pula przy pelnej puli wertykalu: urzadzenie ukrylo wszystkie zywe serwisy
            # sekcji. Wtedy koniec listy, a nie "jest wiecej": apka dociagala puste strony
            # 1-8, a strona 9 szla po calym katalogu do statement timeout (GOON-D9).
            has_more = page < len(feed_pages) or (bool(cand) and (len(cand) >= cand_n or pool_full))
        else:
            # Dalsze strony: najpierw reszta puli, ktorej uklad nie pokazal na stronach
            # 1-8, potem kolejnosc czasu za pula. Zwykly offset od strony 9 powtarzal sceny
            # wyciagniete do przodu i gubil zepchniete w tyl (przeglad kodu 2.11.2026).
            # Za pula idziemy od ostatniej kandydatki (_feed_after), a nie OFFSET cand_n:
            # zostaje tylko przesuniecie o sceny pokazane juz za pula na wczesniejszych
            # stronach (strona 9 zero, strona 10 jedna strona).
            shown = {i for p in feed_pages[:_FEED_DIVERSE_PAGES] for i in p}
            in_pool = {r[0] for r in cand}
            leftover = [r[0] for r in cand if r[0] not in shown]
            k = (page - _FEED_DIVERSE_PAGES - 1) * per_page
            page_ids = leftover[k : k + _want]
            if cand and len(page_ids) < _want and (len(cand) >= cand_n or pool_full):
                last = cand[-1]
                beyond = session.execute(
                    ordered.where(_feed_after(last[2], last[3], last[0]))
                    .with_only_columns(Scene.id)
                    .offset(literal_column(str(max(0, k - len(leftover)))))
                    .limit(literal_column(str(_want + per_page)))
                ).scalars().all()
                page_ids += [i for i in beyond if i not in in_pool][: _want - len(page_ids)]
            has_more = len(page_ids) > per_page
            page_ids = page_ids[:per_page]
        rows = _scenes_in_order(session, page_ids)
    else:
        rows = studio_rows
        origin_ids = None
        if (
            rows is None
            and q
            and origin
            and sort in ("created_at", "release_date")
            and _origin_driven_worth(q, lambda: _title_sample(session))
        ):
            origin_ids = _origin_scene_ids(session, origin)
            if origin_ids is not None:
                ordered = ordered.where(_scene_id_any("origin_scene_ids", origin_ids))
        if rows is None and origin and not q and not origin_sort and sort in ("created_at", "release_date"):
            walked = _search_walk_ids(session, ordered, _off, _want, _ORIGIN_LIST_WALK_BUDGET_MS)
            if walked is not None:
                rows = _scenes_in_order(session, walked)
            else:
                origin_ids = _origin_scene_ids(session, origin, _ORIGIN_LIST_MAX_SCENES)
                if origin_ids is not None:
                    ordered = ordered.where(_scene_id_any("origin_scene_ids", origin_ids))
        if rows is None and origin_ids is None and q and (
            sort == "created_at" or (sort == "release_date" and tag_sort_id is None)
        ):
            rows = _search_walk_rows(
                session,
                ordered,
                q,
                _off,
                _want,
                narrowed=bool(
                    tag_slug_list
                    or perf_id_strings
                    or studio_slug_list
                    or origin
                    or min_quality_p is not None
                    or released_within_days is not None
                    or max_duration_sec is not None
                    or (min_duration_sec or 0) > 600
                ),
            )
        if rows is None:
            rows = (
                session.execute(
                    ordered.offset(literal_column(str(_off))).limit(literal_column(str(_want)))
                )
                .scalars()
                .all()
            )
        has_more = len(rows) > per_page
        rows = rows[:per_page]

    # Filtrowane listy: total = dolna granica z dotychczas-widzianych wierszy, a
    # total_capped=has_more daje UI "N+" (jest kolejna strona). Bez osobnego count query.
    if total is None:
        total = (page - 1) * per_page + len(rows)
        total_capped = has_more

    items = _build_scenes_out_batch(
        session, list(rows), light=True, device_id=device_id, prefer_origin=origin
    )

    return SceneListOut(
        items=items,
        total=total,
        page=page,
        per_page=per_page,
        has_more=has_more,
        total_capped=total_capped,
        hidden_short=hidden_short,
    )


@router.get("/{scene_id}", response_model=SceneOut)
def get_scene(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> SceneOut:
    scene = session.get(Scene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")
    out = _build_scene_out(session, scene, device_id=device_id)
    # Zrodla z ukrytych stron chowamy, o ile zostaje jakies inne. Scena tylko z ukrytych
    # stron (np. z historii albo ulubionych) zostaje grywalna, zamiast pustej sekcji Watch.
    if "site" in _blacklist_kinds(session, device_id):
        hidden = set(session.execute(hidden_origins_subquery(device_id)).scalars())
        visible = [p for p in out.playback_sources if p.origin not in hidden]
        if visible and len(visible) < len(out.playback_sources):
            out.playback_sources = visible
    # CDN porntrex/watchporn oddaje zimny plik po 10-16 s; budzimy start pliku w tle, zanim
    # ktos nacisnie play (app/extractors/cdn_warm.py, zgloszenie 8d554535).
    from app.extractors.cdn_warm import warm_sources

    warm_sources(out.playback_sources)
    return out


@router.get("/{scene_id}/similar", response_model=SceneListOut)
def similar_scenes(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
    limit: int = Query(default=12, ge=1, le=30),
) -> SceneListOut:
    """Sceny podobne do danej, ranking po WSPÓLNYCH performerach (mocny sygnał) i
    tagach (słabszy). Zwraca tylko grywalne sceny (żywy playback), zgodne z bramą JAV
    (JAV↔JAV, nie-JAV↔nie-JAV), z pominięciem blacklist/stubów/samej siebie.

    Wydajność: performerzy są selektywni, więc pula kandydatów z nich jest mała (cap
    _CAND_CAP). Tagi liczymy TYLKO w obrębie tej puli (tanio). Fill z tagów (bounded
    _TAG_FILL_CAP, HAVING >=2 wspólne) odpala się gdy scena ma mało/zero performerów
    (anonimowe tube sceny), inaczej szeroki tag typu 'blowjob' skanowałby setki tysięcy
    wierszy. Cały ranking i sort robimy w Pythonie nad OGRANICZONYMI zbiorami id."""
    scene = session.get(Scene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")

    _empty = SceneListOut(
        items=[], total=0, page=1, per_page=limit, has_more=False, total_capped=False
    )

    perf_ids = session.execute(
        select(ScenePerformer.performer_id).where(ScenePerformer.scene_id == scene_id)
    ).scalars().all()
    # Odsiej ŚMIECIOWYCH performerów: kategorie/studia podszywające się pod performera
    # (over-attribution z luźnego tube-searcha, np. "Big Tits", "Brazzers", "Ball Licking").
    # Sygnał: slug pokrywa się z tagiem I performer NIE ma kanonicznego refa (tpdb/stashdb).
    # Prawdziwi performerzy z tym samym tagiem (tuby tagują sceny nazwiskiem) mają kanoniczny
    # ref → zostają. Bez tego similar klastrował się po "Ball Licking" zamiast po treści.
    if perf_ids:
        junk = set(
            session.execute(
                select(Performer.id).where(
                    Performer.id.in_(perf_ids),
                    exists(select(1).select_from(Tag).where(Tag.slug == Performer.slug)),
                    ~exists(
                        select(1)
                        .select_from(PerformerExternalRef)
                        .join(Source, Source.id == PerformerExternalRef.source_id)
                        .where(
                            PerformerExternalRef.performer_id == Performer.id,
                            Source.kind.in_([SourceKind.tpdb, SourceKind.stashdb]),
                        )
                    ),
                )
            ).scalars().all()
        )
        if junk:
            perf_ids = [p for p in perf_ids if p not in junk]
    tag_ids = session.execute(
        select(SceneTag.tag_id).where(SceneTag.scene_id == scene_id)
    ).scalars().all()
    if not perf_ids and not tag_ids:
        return _empty

    _PERF_W, _TAG_W = 3, 1
    # Pula kandydatów z performerów (bezpiecznik na płodnego performera). Było 1500: przy
    # aktorce z tysiącami scen tagi i widoczność liczyliśmy dla 1500 przypadkowych scen
    # (dwa zapytania po 0,1-0,6 s, na zimnym cache do 2 s, GOON-AT 2.11). Przy remisie
    # wspólnych performerów bierzemy najnowsze, więc 400 wystarcza.
    _CAND_CAP = 400
    _TAG_FILL_CAP = 400   # pula fill z tagów gdy brak performerów

    perf_shared: dict[uuid.UUID, int] = {}
    if perf_ids:
        rows = session.execute(
            select(ScenePerformer.scene_id, func.count().label("c"))
            .join(Scene, Scene.id == ScenePerformer.scene_id)
            .where(
                ScenePerformer.performer_id.in_(perf_ids),
                ScenePerformer.scene_id != scene_id,
            )
            .group_by(ScenePerformer.scene_id, Scene.created_at)
            .order_by(func.count().desc(), Scene.created_at.desc())
            .limit(_CAND_CAP)
        ).all()
        perf_shared = {r[0]: r[1] for r in rows}

    cand_ids: set[uuid.UUID] = set(perf_shared)
    tag_shared: dict[uuid.UUID, int] = {}
    if tag_ids and cand_ids:
        rows = session.execute(
            select(SceneTag.scene_id, func.count(distinct(SceneTag.tag_id)))
            .where(SceneTag.scene_id.in_(cand_ids), SceneTag.tag_id.in_(tag_ids))
            .group_by(SceneTag.scene_id)
        ).all()
        tag_shared = {r[0]: r[1] for r in rows}
    # Fill z tagów gdy performerów mało/brak (anonimowe tube sceny), inaczej pomijamy,
    # bo szeroki tag skanuje setki tysięcy scen.
    if tag_ids and len(cand_ids) < limit * 4:
        # Pula z NAJRZADSZYCH tagów (najwięcej mówią o scenie), po _TAG_SEED_ROWS scen na
        # tag, a wspólne tagi liczymy tylko dla tej puli. Grupowanie po wszystkich tagach
        # sceny naraz czytało całe 'amateur' + 'teen-18' + 'handjob' (600 tys. wierszy,
        # do 5 s). Sceny, które łączą z celem wyłącznie szerokie tagi, i tak są słabo
        # podobne, więc ich pominięcie nic nie psuje.
        _TAG_SEED_TAGS, _TAG_SEED_ROWS = 4, 1500
        tag_sizes = dict(
            session.execute(select(Tag.id, Tag.scene_count).where(Tag.id.in_(tag_ids))).all()
        )
        live_tags = [t for t in tag_ids if (tag_sizes.get(t) or 0) > 0] or list(tag_ids)
        seed_tags = sorted(live_tags, key=lambda t: tag_sizes.get(t) or 0)[:_TAG_SEED_TAGS]
        pool = union(
            *[
                select(SceneTag.scene_id)
                .where(SceneTag.tag_id == t, SceneTag.scene_id != scene_id)
                .limit(_TAG_SEED_ROWS)
                for t in seed_tags
            ]
        ).subquery("pool")
        shared = func.count(distinct(SceneTag.tag_id))
        rows = session.execute(
            select(pool.c.scene_id, shared.label("c"))
            .join(
                SceneTag,
                and_(SceneTag.scene_id == pool.c.scene_id, SceneTag.tag_id.in_(tag_ids)),
            )
            .group_by(pool.c.scene_id)
            .having(shared >= 2)
            .order_by(shared.desc())
            .limit(_TAG_FILL_CAP)
        ).all()
        for sid, c in rows:
            tag_shared.setdefault(sid, c)
            cand_ids.add(sid)

    if not cand_ids:
        return _empty

    # Filtr widoczności (ta sama definicja co lista): grywalne + ten sam wertykał +
    # blacklist + nie-stub + nie-self.
    # Podobne muszą zostać w tym samym wertykale co scena-cel: dla sceny animowanej
    # nie proponujemy zachodnich i odwrotnie (inne namespace'y, zero dedupu).
    target_vertical: str | None = None
    for _name in verticals.VERTICALS:
        if session.execute(
            select(_vertical_source_exists(_name)).select_from(Scene).where(Scene.id == scene_id)
        ).scalar():
            target_vertical = _name
            break
    filt = select(Scene.id).where(
        Scene.id.in_(cand_ids),
        Scene.id != scene_id,
        stub_exclusion_clause(),
        _vertical_source_exists(target_vertical) if target_vertical
        else ~_vertical_source_exists(),
    )
    for _bl in blacklist_clauses(session, device_id, live=True):
        filt = filt.where(_bl)
    valid_ids = set(session.execute(filt).scalars().all())
    if not valid_ids:
        return _empty

    def _score(sid: uuid.UUID) -> int:
        return _PERF_W * perf_shared.get(sid, 0) + _TAG_W * tag_shared.get(sid, 0)

    top_ids = sorted(valid_ids, key=_score, reverse=True)[: limit * 2]
    scenes = session.execute(select(Scene).where(Scene.id.in_(top_ids))).scalars().all()
    scenes.sort(key=lambda sc: (_score(sc.id), sc.created_at), reverse=True)
    scenes = scenes[:limit]

    items = _build_scenes_out_batch(session, list(scenes), light=True, device_id=device_id)
    return SceneListOut(
        items=items, total=len(items), page=1, per_page=limit,
        has_more=False, total_capped=False,
    )


_SXYPRN_POST_RE = re.compile(r"sxyprn\.com/post/([0-9a-f]{6,40})", re.IGNORECASE)


def _sxyprn_thumb_url(page_url: str | None) -> str | None:
    """Dla źródła sxyprn zwraca STABILNY endpoint on-demand resolvera
    (`/proxy/sxyprn-thumb/<id>`) zamiast martwego trafficdeposit URL, token żyje ~1h,
    więc poster resolvujemy przy serwowaniu (bug 2026-06-10)."""
    if not page_url:
        return None
    m = _SXYPRN_POST_RE.search(page_url)
    return f"/proxy/sxyprn-thumb/{m.group(1)}" if m else None


_YOUPORN_WATCH_RE = re.compile(r"youporn\.com/watch/(\d+)", re.IGNORECASE)


def _youporn_thumb_url(page_url: str | None, thumb: str | None) -> str | None:
    """Dla youporn z PODPISANYM posterem (imgproxy `?hash=...&validto=`) zwraca stabilny
    on-demand endpoint `/proxy/youporn-thumb/<video_id>`, zapisany podpis wygasa i CDN
    oddaje 410 (bug-report bebf8c92; 8666 z 62930 źródeł). Statycznych `.../original/N.jpg`
    NIE ruszamy (działają bezterminowo, zero dodatkowych fetchy)."""
    if not page_url or not thumb or "hash=" not in thumb:
        return None
    m = _YOUPORN_WATCH_RE.search(page_url)
    return f"/proxy/youporn-thumb/{m.group(1)}" if m else None


def _is_rotting_thumb(url: str) -> bool:
    """sxyprn/trafficdeposit miniaturki są czasowo podpisane i rotują (asset 404 po
    ~tygodniach, nie odświeżalne server-side; bug 2026-06-10). De-prioritize je w wyborze
    slim-thumbnaila, używamy tylko gdy scena nie ma żadnej innej miniaturki."""
    if "trafficdeposit.com" in url:
        return True
    # imgs.xiaoshenke.net (fullporner) było tu wpisane 2026-08-02, bo host oddawał 200
    # z ~153-bajtową atrapą zamiast obrazu (zgłoszenia a01dc891 / 2fbba822 / b437d5f7).
    # To był stan PRZEJŚCIOWY: pomiar 2026-08-11 na 300 losowych URL-ach z bazy dał
    # 298 prawdziwych JPEG-ów (5-25 kB), tak samo z VPS jak i z łącza domowego.
    # Blokada zdjęta, bo szkodziła bardziej niż pomagała: w SceneDetail (linia ~879)
    # rotting-thumb jest ZEROWANY, więc sceny mające tylko fullporner traciły miniaturę
    # całkowicie („Jakiś problem z miniaturkami z fullporner"). Dotyczyło 53 tys. źródeł.
    # Gdyby atrapy wróciły, filtruj po ROZMIARZE odpowiedzi w image-proxy, nie po hoście.
    # tn.sextu.com (fullvideosporn), CDN odrzuca ruch z IP datacenter (429), więc nasze
    # image-proxy NIGDY tej miniatury nie pobierze (znany problem tego źródła). Traktujemy
    # jak martwą, żeby scena po merge sięgnęła po działającą z innego źródła.
    if "tn.sextu.com" in url:
        return True
    # fastpic.org (galaxyporn i inne re-uploadery), hosting zrywa połączenie zamiast
    # oddać obraz (RemoteProtocolError), czyli martwy. Zerowanie ma tu dodatkowy zysk:
    # scena bez miniatury odpala w apce auto-enrich, który pobiera świeżą ze strony
    # tube'a. Zgłoszenie c2f1dd41; dotyczy 240 z 20213 źródeł galaxyporn.
    return "fastpic.org" in url


def _is_flaky_thumb(url: str) -> bool:
    """Host, który działa BYWA, ale zbyt często pada, żeby wygrywać wybór miniaturki.

    W odróżnieniu od `_is_rotting_thumb` NIE zerujemy takiej miniatury w SceneDetail:
    to nie jest martwy URL, tylko niepewny. Zerowanie powtórzyłoby wpadkę z fullpornerem
    z sierpnia 2026, gdzie sceny mające tylko to źródło traciły obrazek całkowicie.

    Problem był w kolejności wyboru: miniaturkę wygrywał pierwszy origin alfabetycznie,
    a `tube:fullmoviesxxx` sortuje się PRZED `tube:fullporner`, więc chwiejny host
    przykrywał zdrowy. 51 799 z 52 758 takich scen (98%) ma alternatywę, więc degradacja
    niemal zawsze ma czym zastąpić.

    Pomiar 2026-08-13, po 20-25 losowych URL-ach na host:

        img.fullmovies.xxx    12/20 ok   (5× ReadTimeout, 3× 502)   54 019 źródeł
        img.hdporn.gg         16/20 ok   (3× 502, 1× ReadTimeout)   54 267 źródeł
        imgs.xiaoshenke.net   20/20 ok   (fullporner)               68 406 źródeł
        freshporno.org        20/20 ok

    `img.hdporn.gg` dopisany po sprawdzeniu efektu pierwszej wersji: degradacja samego
    fullmovies przesunęła wybór na hdporn (44 z 60 scen), czyli przeniosłaby problem
    zamiast go rozwiązać. Po dopisaniu obu wygrywają hosty ze 100% skutecznością.
    """
    return "img.fullmovies.xxx" in url or "img.hdporn.gg" in url


#: Im niżej, tym gorzej. Używane TYLKO wewnątrz tieru fallback, czyli gdy scena nie ma
#: żadnej zdrowej miniatury i trzeba wybrać mniejsze zło. Bez tego decydowała kolejność
#: alfabetyczna originu, przez co scena mająca fullmovies + hdporn dostawała fullmovies,
#: czyli host o 40% awaryjności zamiast tego o 20%.
_FLAKY_RANK = (
    ("img.hdporn.gg", 1),        # 16/20 ok
    ("img.fullmovies.xxx", 2),   # 12/20 ok
)


def _flaky_rank(url: str) -> int:
    for host, rank in _FLAKY_RANK:
        if host in url:
            return rank
    return 0  # nie-chwiejny (martwy rotting-thumb) — bez preferencji


#: Zrodla sceny ustawiane na poczatek listy. xtapes gra natywnie (65s/38x, 95% udanych, start
#: 4 s), a te same sceny z galaxyporn i porndish ida w 100% i 57% przez WebView (12.11.2026).
_NATIVE_FIRST_ORIGINS = frozenset({"tube:xtapes"})


def _is_preferred_origin(origin: str | None, prefer_origin: str | None) -> bool:
    """Czy to origin, ktory user wlasnie przeglada (`/scenes?origin=`).

    Porownanie substringiem, bo parametr API jest substringowy: `hqporner` ma zlapac
    `tube:hqpornercom`.
    """
    if not prefer_origin or not origin:
        return False
    return prefer_origin.lower() in origin.lower()


def _thumb_tier(thumb: str | None, page_url: str | None) -> int | None:
    """0 = stabilna miniatura, 1 = zapasowa (resolver sxyprn/youporn, rotting, chwiejna),
    None = brak. Te same progi co wybor kafelka na liscie."""
    if _sxyprn_thumb_url(page_url) or _youporn_thumb_url(page_url, thumb):
        return 1
    if not thumb:
        return None
    if _is_rotting_thumb(thumb) or _is_flaky_thumb(thumb):
        return 1
    return 0


def _needs_proxy(url: str) -> bool:
    """Wszystkie thumbnaile z playback_sources są proxowane przez backend.
    Większość CDN-ów porn-tube'ów wymaga Refera (hqporner, mypornerleak/58img,
    inne sxyprn/eporner CDN-y), expo-image nie wysyła Referera.
    Self-hosted lub backend-internal URL-e (zaczynające się od `/`) skipujemy."""
    return url.startswith("http") and not url.startswith("/proxy/")


def _wrap_image_proxy(url: str, referer: str) -> str:
    """Wraps a thumbnail URL through /proxy/img/{token}/img.jpg. Klient nie musi
    znać sekretu Referer, backend wstawi sam. Long TTL (30d) bo thumby
    są stabilne, krótkie ttl by tylko niepotrzebnie zaśmiecało cache."""
    from app.api.stream_proxy import make_token
    # stable_bucket_sec=7d → proxied URL identyczny przez tydzień → expo-image
    # disk-cache hit zamiast re-download miniatur przy każdym fetchu listy / starcie apki.
    token = make_token(url, referer, ttl_sec=30 * 24 * 3600, stable_bucket_sec=7 * 24 * 3600)
    # Path zachowuje rozszerzenie żeby HTTP Content-Type był rozpoznany.
    ext = os.path.splitext(url.split("?")[0])[1].lstrip(".") or "jpg"
    return f"/proxy/img/{token}/img.{ext}"


def _build_scenes_out_batch(
    session: Session,
    scenes: list[Scene],
    *,
    light: bool = False,
    device_id: str = LEGACY_DEVICE,
    prefer_origin: str | None = None,
) -> list[SceneOut]:
    """Batch-fetch wszystkich relacji dla N scen w 7 zapytaniach (zamiast 7×N).

    Eliminuje N+1 w listach scen, `/scenes?per_page=24` szło z ~9.6s do <500ms.
    Pojedyncza scena (`/scenes/{id}`) idzie tą samą drogą z `light=False`: wcześniej
    miała osobną kopię, w której reguły źródeł zdążyły się rozjechać z tą.

    `light=True` (listy/grid): pomija `tags` i `external_refs` (kafelek SceneTile ich
    NIE używa, a SceneDetail re-fetchuje pełną scenę osobno) i ślimaczy `playback_sources`
    do 1 wpisu z samą miniaturką (kafelek czyta tylko thumbnail_url/animated_thumbnail_url).
    Mniej DB + mniej payloadu + szybszy parse na kliencie (perf 2026-06-07).
    """
    from collections import defaultdict
    if not scenes:
        return []

    scene_ids = [s.id for s in scenes]
    studio_ids = list({s.studio_id for s in scenes if s.studio_id is not None})

    # 1) Studios
    studios_by_id: dict = {}
    if studio_ids:
        for st in session.execute(
            select(Studio).where(Studio.id.in_(studio_ids))
        ).scalars():
            studios_by_id[st.id] = st

    # 2) Performers
    perf_rows = session.execute(
        select(ScenePerformer, Performer)
        .join(Performer, Performer.id == ScenePerformer.performer_id)
        .where(ScenePerformer.scene_id.in_(scene_ids))
        .order_by(ScenePerformer.position.asc().nullslast())
    ).all()
    performers_by_scene: dict = defaultdict(list)
    for sp, p in perf_rows:
        performers_by_scene[sp.scene_id].append(
            PerformerOut(
                id=p.id,
                canonical_name=p.canonical_name,
                slug=p.slug,
                gender=p.gender.value if p.gender else None,
                as_alias=credited_alias(sp.as_alias, p.canonical_name),
            )
        )

    # 3) Tags + 4) External refs, kafelek listy ich nie używa; w light mode pomijamy
    # (SceneDetail re-fetchuje pełną scenę przez /scenes/{id}).
    tags_by_scene: dict = defaultdict(list)
    refs_by_scene: dict = defaultdict(list)
    if not light:
        tag_rows = session.execute(
            select(SceneTag.scene_id, Tag)
            .join(Tag, Tag.id == SceneTag.tag_id)
            .where(SceneTag.scene_id.in_(scene_ids))
        ).all()
        for sid, t in tag_rows:
            tags_by_scene[sid].append(TagOut.model_validate(t))

        ref_rows = session.execute(
            select(SceneExternalRef, Source)
            .join(Source, Source.id == SceneExternalRef.source_id)
            .where(SceneExternalRef.scene_id.in_(scene_ids))
        ).all()
        for ref, src in ref_rows:
            refs_by_scene[ref.scene_id].append(
                ExternalRefOut(
                    source=src.name,
                    external_id=ref.external_id,
                    url=ref.url,
                    last_seen=ref.last_seen,
                )
            )

    # 5) Playback sources. Light mode: tylko miniaturka (jedna na scenę), kafelek
    # czyta wyłącznie playback_sources[].thumbnail_url / animated_thumbnail_url.
    pb_by_scene: dict = defaultdict(list)
    # origin per scena, wyłącznie do policzenia `vertical` (obie ścieżki go wypełniają).
    origins_by_scene: dict = {}
    if light:
        pb_light = session.execute(
            select(
                PlaybackSource.scene_id,
                PlaybackSource.thumbnail_url,
                PlaybackSource.animated_thumbnail_url,
                PlaybackSource.page_url,
                # origin dociągamy wyłącznie po to, żeby policzyć `vertical` (tania kolumna
                # z tego samego wiersza, zero dodatkowych zapytań). Do samego kafelka
                # nieużywany, slim wpis niżej dostaje origin="".
                PlaybackSource.origin,
            )
            .where(
                PlaybackSource.scene_id.in_(scene_ids),
                PlaybackSource.dead_at.is_(None),
            )
            .order_by(PlaybackSource.origin.asc())
        ).all()
        # Pierwsza miniaturka + pierwszy animated per scena (1 slim wpis). De-prioritize
        # sxyprn/trafficdeposit thumbnaile, są podpisane czasowo i ROTUJĄ (asset 404 po
        # ~tygodniach, nie da się re-signować; bug 2026-06-10). Wolimy miniaturkę z innego
        # źródła gdy istnieje; sxyprn bierzemy tylko gdy nic innego nie ma (świeże jeszcze
        # działają, martwe → mobile pokazuje placeholder zamiast broken-image).
        thumb_by_scene: dict = {}
        thumb_fallback: dict = {}
        anim_by_scene: dict = {}
        # Miniatury, ktore u zrodla oddaly 404 (app/dead_thumbs.py): bierzemy z innego zrodla
        # sceny. Po scaleniu kafelek trafial na skasowany starszy upload (zgloszenie 9a5d2416).
        from app import dead_thumbs

        dead = dead_thumbs.dead_among(session, [row[1] for row in pb_light])
        for sid, thumb, anim, page_url, origin in pb_light:
            origins_by_scene.setdefault(sid, []).append(origin)
            sxy = _sxyprn_thumb_url(page_url)
            yp = _youporn_thumb_url(page_url, thumb)
            if sxy:
                # sxyprn → żywy on-demand resolver (martwy stored URL ignorujemy),
                # tier fallback: użyty tylko gdy scena nie ma stabilniejszej miniatury.
                thumb_fallback.setdefault(sid, (sxy, page_url, origin))
            elif yp:
                # youporn z podpisanym (wygasającym) posterem → on-demand resolver.
                # Też tier fallback: statyczna miniatura z innego źródła jest tańsza.
                thumb_fallback.setdefault(sid, (yp, page_url, origin))
            elif thumb and thumb not in dead:
                if _is_rotting_thumb(thumb) or _is_flaky_thumb(thumb):
                    # Martwe ORAZ chwiejne lądują w tierze fallback: użyte tylko wtedy,
                    # gdy scena nie ma stabilniejszej miniatury z innego źródła. W obrębie
                    # samego fallbacku wybieramy mniejsze zło wg `_FLAKY_RANK`, bo inaczej
                    # decydowałaby kolejność alfabetyczna originu i scena z fullmovies +
                    # hdporn dostawała gorszy z dwóch (pomiar: 38 z 60 takich scen).
                    prev = thumb_fallback.get(sid)
                    if prev is None or _flaky_rank(thumb) < _flaky_rank(prev[0]):
                        thumb_fallback[sid] = (thumb, page_url, origin)
                elif sid not in thumb_by_scene or _is_preferred_origin(origin, prefer_origin):
                    # Gdy user przeglada KONKRETNY serwis, jego miniaturka wygrywa.
                    # Wczesniej decydowala kolejnosc alfabetyczna originu, wiec na liscie
                    # hqporner kafelki scen wspoldzielonych z fullpornerem bralo
                    # `tube:fullporner` (< `tube:hqpornercom`), a czesc tych miniaturek to
                    # 153-bajtowa atrapa z imgs.xiaoshenke.net oddawana z kodem 200. Efekt:
                    # puste kafelki podpisane FULLPORNER na liscie hqporner, mimo ze ta
                    # sama scena miala obok zdrowa miniaturke hqporner (zgloszenie 1df50de3).
                    thumb_by_scene[sid] = (thumb, page_url, origin)
            if anim and (sid not in anim_by_scene or _is_preferred_origin(origin, prefer_origin)):
                anim_by_scene[sid] = (anim, page_url, origin)
        # Uzupełnij scenami które mają TYLKO rotting thumbnail (sxyprn-only).
        for sid, val in thumb_fallback.items():
            thumb_by_scene.setdefault(sid, val)
        for sid in scene_ids:
            t = thumb_by_scene.get(sid)
            a = anim_by_scene.get(sid)
            if not t and not a:
                continue
            t_url = t[0] if t else None
            a_url = a[0] if a else None
            ref = (t or a)[1]
            if t_url and _needs_proxy(t_url):
                t_url = _wrap_image_proxy(t_url, ref)
            if a_url and _needs_proxy(a_url):
                a_url = _wrap_image_proxy(a_url, ref)
            # `origin` niesiemy PRAWDZIWY (źródła wybranej miniatury): kafelek pokazuje
            # nazwę serwisu (element z makiety C, 2026-08-18). `id`/`page_url` zostają
            # sentinelem, bo SceneDetail i tak re-fetchuje pełne źródła.
            pb_by_scene[sid].append(
                PlaybackSourceOut(
                    id=uuid.UUID(int=0), origin=(t or a)[2] or "", page_url="",
                    thumbnail_url=t_url, animated_thumbnail_url=a_url,
                )
            )
    else:
        pb_rows = session.execute(
            select(PlaybackSource)
            .where(
                PlaybackSource.scene_id.in_(scene_ids),
                PlaybackSource.dead_at.is_(None),
            )
            .order_by(PlaybackSource.origin.asc())
        ).scalars().all()
        # Jedno zrodlo na origin (hoster). Zmergowana scena czesto ma kilka uploadow z
        # JEDNEGO tube'a (re-enkody, wersje 4K: bug-report aa79a995 "2 linki, oba do
        # porntrex"), w UI to nierozroznialne linki resolwowane tym samym extractorem.
        # Zostaje najlepszy: dlugosc zgodna ze scena, potem jakakolwiek dlugosc, potem
        # pierwszy (stabilnie, zapytanie jest origin-asc).
        dur_by_scene = {sc.id: sc.duration_sec for sc in scenes}
        # Martwa miniatura zwykle znaczy skasowany upload: przy dwoch zrodlach z tego samego
        # tuba bierzemy to z zywa (app/dead_thumbs.py, zgloszenie 9a5d2416).
        from app import dead_thumbs

        dead = dead_thumbs.dead_among(session, [p.thumbnail_url for p in pb_rows])

        def _origin_pick_key(p: PlaybackSource) -> tuple[int, int, int]:
            dur = dur_by_scene.get(p.scene_id)
            dur_match = 0 if (dur and p.duration_sec and abs(p.duration_sec - dur) <= 5) else 1
            return (dur_match, 1 if p.thumbnail_url in dead else 0, 0 if p.duration_sec else 1)

        best_by_origin: dict[tuple, PlaybackSource] = {}
        for p in pb_rows:
            key = (p.scene_id, p.origin or "")
            cur = best_by_origin.get(key)
            if cur is None or _origin_pick_key(p) < _origin_pick_key(cur):
                best_by_origin[key] = p
        # Ten sam podzial co na liscie (light): stabilna miniatura wygrywa, zapasowa (sxyprn,
        # youporn, rotting, chwiejna) tylko gdy scena nie ma lepszej. Wczesniej szczegoly
        # zerowaly rotting zawsze, wiec scena z jednym zrodlem (fullvideosporn z tn.sextu.com)
        # miala kafelek na liscie, a pusty naglowek w scenie (zgloszenie 66c4b02f, 2026-11-09).
        best_tier: dict = {}

        def _live_thumb(p: PlaybackSource) -> str | None:
            return None if p.thumbnail_url in dead else p.thumbnail_url

        for p in best_by_origin.values():
            tier = _thumb_tier(_live_thumb(p), p.page_url)
            if tier is not None:
                best_tier[p.scene_id] = min(tier, best_tier.get(p.scene_id, tier))
        for p in best_by_origin.values():
            origins_by_scene.setdefault(p.scene_id, []).append(p.origin)
            out = PlaybackSourceOut.model_validate(p)
            # sxyprn/trafficdeposit stored thumb rotuje (404 po ~tygodniach). SceneDetail
            # bierze PIERWSZE źródło z thumbem (origin ASC → sxyprncom często pierwsze), więc
            # bez tego pokazywał martwy obraz mimo że LISTA używała żywej wersji (report:
            # "na liście jest miniaturka, w scenie nie"). Podmieniamy na żywy resolver;
            # inne martwe rotting-thumby zerujemy → mobile bierze kolejne źródło / placeholder.
            sxy = _sxyprn_thumb_url(p.page_url)
            yp = _youporn_thumb_url(p.page_url, out.thumbnail_url)
            if sxy:
                out.thumbnail_url = sxy
            elif yp:
                out.thumbnail_url = yp
            elif p.thumbnail_url in dead:
                out.thumbnail_url = None
            tier = _thumb_tier(_live_thumb(p), p.page_url)
            if tier is not None and tier > best_tier.get(p.scene_id, tier):
                # Inne zrodlo tej sceny ma lepsza; SceneDetail bierze pierwsza niepusta.
                out.thumbnail_url = None
            if out.thumbnail_url and _needs_proxy(out.thumbnail_url):
                out.thumbnail_url = _wrap_image_proxy(out.thumbnail_url, p.page_url)
            if out.animated_thumbnail_url and _needs_proxy(out.animated_thumbnail_url):
                out.animated_thumbnail_url = _wrap_image_proxy(out.animated_thumbnail_url, p.page_url)
            pb_by_scene[p.scene_id].append(out)

        # Natywny resolve PRZED WebView-fallbackiem (IP-bound, ad-heavy: fpoxxx, pornxpph...).
        # Po samym origin-asc fpoxxx-WebView stal przed dzialajacym freshporno (bug-report
        # 2026-06-07). W grupie od najszybszego dla tego urzadzenia (app/playback_rank.py,
        # 16.11.2026; wczesniej alfabetycznie), origin tylko rozstrzyga remis.
        from app import playback_rank
        from app.extractors import is_vps_blocked_fallback

        ranker = playback_rank.ranker_for(session, device_id)

        def _resolve_rank(origin: str | None) -> int:
            if not origin:
                return 1
            if origin in _NATIVE_FIRST_ORIGINS:
                return -1
            sitetag = origin.split(":", 1)[1] if ":" in origin else origin
            return 1 if is_vps_blocked_fallback(sitetag) else 0

        for outs in pb_by_scene.values():
            outs.sort(key=lambda o: (_resolve_rank(o.origin), ranker.cost(o.origin), o.origin or ""))

    # 6) Progress (device-scoped)
    progress_by_scene: dict = {}
    for prog in session.execute(
        select(ScenePlayProgress).where(
            ScenePlayProgress.scene_id.in_(scene_ids),
            ScenePlayProgress.device_id == device_id,
        )
    ).scalars():
        progress_by_scene[prog.scene_id] = prog

    # 7) Favorites (device-scoped)
    fav_scene_ids: set = set(
        session.execute(
            select(FavoriteScene.scene_id).where(
                FavoriteScene.scene_id.in_(scene_ids),
                FavoriteScene.device_id == device_id,
            )
        ).scalars()
    )
    # 8) Watch later (device-scoped), tylko pelna scena: przycisk jest na ekranie sceny.
    later_scene_ids: set = set()
    if not light:
        later_scene_ids = set(
            session.execute(
                select(WatchLaterScene.scene_id).where(
                    WatchLaterScene.scene_id.in_(scene_ids),
                    WatchLaterScene.device_id == device_id,
                )
            ).scalars()
        )

    out: list[SceneOut] = []
    for scene in scenes:
        studio_out = None
        if scene.studio_id is not None and scene.studio_id in studios_by_id:
            studio_out = StudioOut.model_validate(studios_by_id[scene.studio_id])
        progress = progress_by_scene.get(scene.id)
        out.append(
            SceneOut(
                id=scene.id,
                title=scene.title,
                slug=scene.slug,
                release_date=scene.release_date,
                duration_sec=scene.duration_sec,
                description=scene.description,
                code=scene.code,
                director=scene.director,
                studio=studio_out,
                performers=performers_by_scene.get(scene.id, []),
                tags=tags_by_scene.get(scene.id, []),
                external_refs=refs_by_scene.get(scene.id, []),
                playback_sources=pb_by_scene.get(scene.id, []),
                vertical=verticals.vertical_for_origins(origins_by_scene.get(scene.id, ())),
                max_quality_p=scene.max_quality_p,
                created_at=scene.created_at,
                backfill=scene.backfill,
                last_played_at=progress.last_played_at if progress else None,
                finished=progress.finished if progress else False,
                position_sec=progress.position_sec if progress else 0,
                is_favorite=scene.id in fav_scene_ids,
                is_watch_later=scene.id in later_scene_ids,
            )
        )
    return out


def _build_scene_out(session: Session, scene: Scene, *, device_id: str = LEGACY_DEVICE) -> SceneOut:
    """Pelna scena (detal): ta sama sciezka co listy, bez przycinania zrodel."""
    return _build_scenes_out_batch(session, [scene], light=False, device_id=device_id)[0]


@router.delete("/{scene_id}/tags/{tag_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_tag_from_scene(
    scene_id: uuid.UUID,
    tag_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    """Usuwa relację scene↔tag (np. user uznał że tag jest błędny dla tej sceny).

    Idempotent: brak relacji = success. Nie kasuje samego Tag-a, inne sceny mogą
    z niego korzystać. Sam tag zostaje w słowniku tagów.
    """
    check_action("remove_tag", device_id)
    rel = session.execute(
        select(SceneTag).where(SceneTag.scene_id == scene_id, SceneTag.tag_id == tag_id)
    ).scalar_one_or_none()
    if rel is None:
        return
    session.delete(rel)
    session.commit()


@router.delete(
    "/{scene_id}/performers/{performer_id}", status_code=status.HTTP_204_NO_CONTENT
)
def remove_performer_from_scene(
    scene_id: uuid.UUID,
    performer_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> None:
    """Usuwa relację scene↔performer (false-match dedup zostawił nie tą osobę).

    Idempotent. Sama Performer zostaje. Użyteczne np. gdy fuzzy match aliasu
    "Bella" wciągnął Anna Bella sceny pod Bad Bella, lub Miss Teela na xnxx
    została przypisana do scen w których jej nie ma (zgłoszenia 2026-05-10).
    """
    check_action("remove_performer", device_id)
    rel = session.execute(
        select(ScenePerformer).where(
            ScenePerformer.scene_id == scene_id,
            ScenePerformer.performer_id == performer_id,
        )
    ).scalar_one_or_none()
    if rel is None:
        return
    session.delete(rel)
    session.commit()


class SceneHideOut(BaseModel):
    scene_id: uuid.UUID
    playback_marked_dead: int


@router.post("/{scene_id}/hide", response_model=SceneHideOut)
def hide_scene(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> SceneHideOut:
    """Ukryj scenę (user long-press → „usuń"). Oznacza wszystkie playback_sources
    jako dead → scena wypada z list (has_playback=false). Odwracalne w DB (dead_at).
    Nie kasujemy wiersza sceny, zachowujemy refs/dedup, tylko znika z UI."""
    from app.dead_sources import mark_dead

    if session.get(Scene, scene_id) is None:
        raise HTTPException(status_code=404, detail="scene not found")
    check_action("hide_scene", device_id)
    rows = session.execute(
        select(PlaybackSource).where(
            PlaybackSource.scene_id == scene_id,
            PlaybackSource.dead_at.is_(None),
        )
    ).scalars().all()
    for p in rows:
        # Urzadzenie w powodzie: da sie znalezc i cofnac ukrycia jednego urzadzenia.
        mark_dead(p, f"user hid scene (long-press) dev:{device_id[:16]}")
    session.commit()
    return SceneHideOut(scene_id=scene_id, playback_marked_dead=len(rows))


class SceneMergeOut(BaseModel):
    keep_id: uuid.UUID
    dropped_id: uuid.UUID


@router.post("/{keep_id}/merge/{drop_id}", response_model=SceneMergeOut)
def merge_duplicate_scene(
    keep_id: uuid.UUID,
    drop_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    device_id: Annotated[str, Depends(get_device_id)],
) -> SceneMergeOut:
    """Scal `drop_id` w `keep_id` (user long-press → „oznacz duplikat" → wybór drugiej
    sceny). Przenosi refs/performers/tags/fingerprints/playback (scene_merge), kasuje
    `drop`. keep = scena na której user trzyma (zostaje), drop = wskazany duplikat."""
    from app.resolve.scene_merge import MergeError, merge_scenes

    if keep_id == drop_id:
        raise HTTPException(status_code=400, detail="keep_id == drop_id")
    check_action("merge_scene", device_id)
    if session.get(Scene, keep_id) is None or session.get(Scene, drop_id) is None:
        raise HTTPException(status_code=404, detail="scene not found")
    try:
        merge_scenes(session, keep_id=keep_id, drop_id=drop_id, resolved_by="user_long_press_duplicate")
    except MergeError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    session.commit()
    return SceneMergeOut(keep_id=keep_id, dropped_id=drop_id)


class EnrichTagsOut(BaseModel):
    scene_id: uuid.UUID
    added: int
    tube_used: str | None
    tags: list[str]


@router.post("/{scene_id}/enrich-tags", response_model=EnrichTagsOut)
def enrich_tags_from_tube(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
) -> EnrichTagsOut:
    """Pobiera page HTML z dowolnego tube playback_source dla tej sceny i scrape'uje
    tagi (categories/tags). Dodaje brakujące do scene_tags.

    Mobile wywołuje to przy otwarciu SceneDetail jeśli scena ma 0 tagów AND ma
    tube source z obsługiwanym extractorem (porntrex/youporn/xvideos/xnxx/xhamster/
    eporner/hqporner).

    Idempotent: ponowne wywołanie z tymi samymi tagami nic nie robi (UNIQUE PK
    scene_tags). Konkretne tube źródło wybierane wg priority listy (mainstream
    bardziej rzetelne niż aggregator).
    """
    from app.extractors._fetch import browser_get
    from app.extractors.tag_extract import EXTRACTORS, extract_tags
    from app.normalize.scenes import NormalizedTag
    from app.normalize.text import slugify
    from app.resolve.tag_resolver import resolve_tag, resolve_tags_by_altkey

    scene = session.get(Scene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")

    # Priority: mainstream tubes (bogate metadane) > niche (mniej tagów albo garbage).
    PRIORITY = ["xhamstercom", "porntrexcom", "epornercom", "youporncom",
                "xvideoscom", "xnxxcom"]
    sources = session.execute(
        select(PlaybackSource).where(
            PlaybackSource.scene_id == scene_id,
            PlaybackSource.dead_at.is_(None),
        )
    ).scalars().all()

    # Wybierz pierwsze źródło wg priority listy które ma supported extractor
    chosen = next(
        (src for tag in PRIORITY for src in sources if src.origin == f"tube:{tag}"), None
    )
    if chosen is None:
        # Fallback: dowolne źródło z extractorem
        chosen = next(
            (
                src for src in sources
                if src.origin.startswith("tube:") and src.origin.split(":", 1)[1] in EXTRACTORS
            ),
            None,
        )

    if chosen is None:
        return EnrichTagsOut(scene_id=scene_id, added=0, tube_used=None, tags=[])

    sitetag = chosen.origin.split(":", 1)[1]
    # Polaczenie z baza wraca do puli na czas pobierania strony (expire_on_commit=False),
    # inaczej wolny tub trzymal je do 15-45 s (przeglad kodu 2.11.2026).
    session.commit()
    try:
        r = browser_get(chosen.page_url, timeout=15.0, follow_redirects=True)
        r.raise_for_status()
    except Exception as e:
        log.warning("enrich-tags fetch failed for %s: %s", chosen.page_url, e)
        return EnrichTagsOut(scene_id=scene_id, added=0, tube_used=sitetag, tags=[])

    tag_names = extract_tags(sitetag, r.text)
    if not tag_names:
        return EnrichTagsOut(scene_id=scene_id, added=0, tube_used=sitetag, tags=[])

    # Upsert: dla każdego taga utwórz/znajdź Tag, dorzuć SceneTag idempotentnie.
    # Używamy PostgreSQL INSERT ... ON CONFLICT DO NOTHING zamiast ORM session.add()
    # bo `resolve_tag` robi session.flush() w pętli, emitując pending SceneTag INSERT
    # z poprzednich iteracji, gdy 2 concurrent enrich-tags collide na tym samym
    # (scene_id, tag_id), drugi flush dostaje UniqueViolation (GOON-H, 4 events
    # w 10h mimo wcześniejszego seen_tag_ids fix). ON CONFLICT skip'uje silently.
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    from app.normalize.tag_stoplist import is_junk_tag

    # Istniejące tagi jednym zapytaniem po slugach. resolve_tag robi 1-4 zapytania na
    # tag (Sentry N+1 przy 20-40 tagach ze strony), więc woła się go już tylko dla
    # nowych nazw i dla slugów z końcówką litera+"2", które kanonizuje po swojemu.
    from app.normalize.tag_synonyms import canonical_tag_slug

    slugs = {canonical_tag_slug(slugify(n)) for n in tag_names}
    direct = [
        s for s in slugs
        if s and len(s) <= 120 and not is_junk_tag(s)
        and not (len(s) > 1 and s[-1] == "2" and s[-2].isalpha())
    ]
    by_slug = (
        {t.slug: t for t in session.execute(select(Tag).where(Tag.slug.in_(direct))).scalars()}
        if direct else {}
    )
    # Nazwy spoza slugow: wariant pisowni istniejacego tagu (alnum-klucz, liczba mnoga)
    # tez jednym zapytaniem. resolve_tag zostaje tylko dla naprawde nowych nazw.
    direct_set = set(direct)
    by_alt = resolve_tags_by_altkey(
        session,
        [n for n in tag_names if slugify(n) in direct_set and slugify(n) not in by_slug],
    )
    tag_ids: list = []
    for name in tag_names:
        slug = canonical_tag_slug(slugify(name))
        tag = by_slug.get(slug) or by_alt.get(name)
        if tag is None:
            tag = resolve_tag(session, norm=NormalizedTag(name=name, slug=slug, external_id=None))
        if tag is not None and tag.id not in tag_ids:
            tag_ids.append(tag.id)
    added = 0
    if tag_ids:
        # Jeden INSERT; sortowane id, żeby dwa równoległe wywołania dla tej samej sceny
        # zakładały blokady w tej samej kolejności.
        result = session.execute(
            pg_insert(SceneTag.__table__)
            .values([{"scene_id": scene_id, "tag_id": t, "source_id": None} for t in sorted(tag_ids)])
            .on_conflict_do_nothing(index_elements=["scene_id", "tag_id"])
            .returning(SceneTag.__table__.c.tag_id)
        )
        added = len(result.fetchall())
    session.commit()
    return EnrichTagsOut(scene_id=scene_id, added=added, tube_used=sitetag, tags=tag_names)


class EnrichDurationOut(BaseModel):
    scene_id: uuid.UUID
    duration_sec: int | None
    tube_used: str | None


@router.post("/{scene_id}/enrich-duration", response_model=EnrichDurationOut)
def enrich_duration_from_tube(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
) -> EnrichDurationOut:
    """Wyciąga duration z dowolnego tube playback_source, wszystkie znane tube'y
    udostępniają duration na detail page (og:video:duration lub LD-JSON ISO 8601).

    Mobile wywołuje to przy otwarciu SceneDetail gdy scene.duration_sec jest null
    AND ma tube source. Dla dedupu duration to najsilniejszy single signal, bez
    niego sceny z weak title-only score są capowane na 0.85 (review queue).

    Idempotent: zwraca aktualne duration_sec jeśli już ustawione.
    """
    from app.extractors.duration_extract import ORIGIN_DURATION_RESOLVERS
    from app.scheduler.duration_backfill import _fetch_one, store_found_duration

    scene = session.get(Scene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")

    if scene.duration_sec is not None:
        return EnrichDurationOut(
            scene_id=scene_id, duration_sec=scene.duration_sec, tube_used=None
        )

    # Tylko originy z potwierdzonym parserem, przez ten sam kod co kolejka dlugosci (pobranie
    # z zapasem proxy, porndish bez cudzego wpisu, bramka skrotow). Ogolny
    # `extract_duration_sec` lapal dlugosci z "powiazanych" i z reklam porntrex, a zla
    # dlugosc jest gorsza niz brak, bo idzie do dedupu (przeglad 2026-11-09).
    sources = [
        (src.page_url, src.origin)
        for src in session.execute(
            select(PlaybackSource).where(
                PlaybackSource.scene_id == scene_id,
                PlaybackSource.dead_at.is_(None),
                PlaybackSource.origin.in_(list(ORIGIN_DURATION_RESOLVERS)),
            )
        ).scalars().all()
    ][:3]

    session.commit()  # polaczenie wraca do puli na czas pobierania, jak w enrich-tags
    for page_url, origin in sources:
        _sid, d, _gone, _blocked = _fetch_one((scene_id, page_url, origin))
        if not d:
            continue
        reason = store_found_duration(
            session, scene_id=scene_id, page_url=page_url, origin=origin, duration_sec=d
        )
        session.commit()
        if reason:
            log.info("enrich-duration %s: %s %s s, zrodlo wylaczone (%s)", scene_id, origin, d, reason)
            continue
        return EnrichDurationOut(
            scene_id=scene_id,
            duration_sec=d,
            tube_used=origin.split(":", 1)[1] if ":" in origin else None,
        )

    return EnrichDurationOut(scene_id=scene_id, duration_sec=None, tube_used=None)


class EnrichThumbOut(BaseModel):
    scene_id: uuid.UUID
    thumbnail_url: str | None
    tube_used: str | None
    sources_updated: int


@router.post("/{scene_id}/enrich-thumbnail", response_model=EnrichThumbOut)
def enrich_thumbnail_from_tube(
    scene_id: uuid.UUID,
    session: Annotated[Session, Depends(get_session)],
    force: bool = False,
) -> EnrichThumbOut:
    """Pobiera strone tuba i wyciaga miniature (og:image / twitter:image / LD-JSON
    thumbnailUrl / KVS html5player). Mobile wola to przy otwarciu SceneDetail bez dobrej
    miniatury i z przycisku "Refresh thumbnail" (`force=true`, zgloszenie d3376a71).

    Od 2026-11-09 (przeglad miniatur):
      - "dobra miniatura juz jest" liczy sie po tierze (`_thumb_tier`), nie po samym adresie:
        scena z sama martwa albo chwiejna miniatura tez dostaje probe;
      - wynik trafia tylko do zrodla, ktorego strone pobralismy. Wczesniej jeden obrazek szedl
        do wszystkich zrodel sceny (28 z 29 scen z `//ptx.cdntrex.com` mialo adres porntrex na
        zrodlach fullporner, sxyprn i eporner);
      - adres przez `normalize_image_url`, strona przez `page_get` (zapas proxy);
      - hqporner pomijamy: pierwsze `_main.jpg` na stronie sceny to w 90% cudza okladka
        (okladke daje tylko kafelek listingu, hqporner_browse.py)."""
    from app.extractors._fetch import page_get
    from app.extractors.thumb_extract import extract_thumbnail_url
    from app.normalize.images import normalize_image_url

    scene = session.get(Scene, scene_id)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")

    sources = session.execute(
        select(PlaybackSource).where(
            PlaybackSource.scene_id == scene_id,
            PlaybackSource.dead_at.is_(None),
            PlaybackSource.origin.like("tube:%"),
        )
    ).scalars().all()

    stable = [s for s in sources if _thumb_tier(s.thumbnail_url, s.page_url) == 0]
    if stable and not force:
        return EnrichThumbOut(
            scene_id=scene_id,
            thumbnail_url=stable[0].thumbnail_url,
            tube_used=None,
            sources_updated=0,
        )

    session.commit()  # polaczenie wraca do puli na czas pobierania, jak w enrich-tags
    unchanged: str | None = None
    for src in sources:
        if src.origin == "tube:hqpornercom":
            continue
        # sxyprn i podpisany youporn i tak ida przez resolver na zywo (/proxy/*-thumb).
        if _sxyprn_thumb_url(src.page_url) or _youporn_thumb_url(src.page_url, src.thumbnail_url):
            continue
        if not force and _thumb_tier(src.thumbnail_url, src.page_url) == 0:
            continue
        try:
            r = page_get(src.page_url, timeout=15.0, follow_redirects=True)
            r.raise_for_status()
        except Exception as e:
            log.debug("enrich-thumbnail fetch failed for %s: %s", src.page_url, e)
            continue
        thumb = normalize_image_url(extract_thumbnail_url(r.text), base=src.page_url)
        if not thumb:
            continue
        if thumb == src.thumbnail_url:
            # Strona oddaje ten sam chwiejny adres: probujemy nastepne zrodlo.
            unchanged = unchanged or thumb
            continue
        src.thumbnail_url = thumb
        session.commit()
        return EnrichThumbOut(
            scene_id=scene_id,
            thumbnail_url=thumb,
            tube_used=src.origin.split(":", 1)[1] if ":" in src.origin else None,
            sources_updated=1,
        )

    return EnrichThumbOut(
        scene_id=scene_id, thumbnail_url=unchanged, tube_used=None, sources_updated=0
    )
