"""Gotowe filtry tresci: jeden przelacznik chowa cala grupe scen (18.11.2026).

'lgbt' ("Hide gay, bi and trans scenes", zgloszenia 86a9ec72 i 285df87e). Tagi sa
rozdrobnione: shemale, trans-anal, guy-fucks-trans, ladyboy-masturbation i ok. 1600
innych wariantow w 11.2026, a tuby codziennie dodaja nowe. Recznie dodane do listy
ukrytych zasmiecaly ekran i nie lapaly nowych, wiec filtr dopasowuje slug tagu po
wzorcu i bierze tez sceny z osobami oznaczonymi jako trans (gender z StashDB/TPDB).
Sceny z tubow czesto nie maja tagow wcale ("Stunning Blonde Shemale In Pink Lingerie" na
eporner), wiec filtr patrzy tez na slowa w tytule (title_normalized, ten sam zestaw slow).

Od 20.11.2026 takze filmy (lgbt_movie_clauses w GET /movies) i studia, ktorych filmy w
co najmniej 70% maja tagi z grupy (LgbtIds.studios).

Od 24.11.2026 sceny z grupy siedza w tabeli content_filter_scenes (worker: nowe sceny co kilka
minut, calosc co godzine), a na zywo zostaje tylko tytul scen nowszych od przeliczenia.

Sceny lesbijskie zostaja: to osobna, duza kategoria, ktora uzytkownik moze schowac
tagiem. Tag z "bi" i "lesbian" naraz (bisexual-lesbian) tez zostaje.

Identyfikatory tagow i osob (1601 tagow i 2591 osob 18.11.2026) licza sie ok. 3,8 s
(regex po 333 tys. tagow), wiec w tle: przy starcie API (warm) i co godzine, a zapytanie
bierze ostatnia gotowa wersje. W zapytaniu ida jako jedna tablica (= ANY), nie tysiac
parametrow.

Tytul sprawdzamy podzialem na slowa (string_to_array i &&) plus LIKE dla slow sklejonych, nie
wyrazeniem regularnym z granicami slow: kosztowalo ok. 50 us na wiersz, a glowny feed z filtrem
przechodzi po kilkudziesieciu tysiacach scen, zanim zbierze strone (66 tys. scen i 4 s z 10 s
calego zapytania u osoby z filtrem i ukrytymi stronami, 21.11.2026). Slowa daja ten sam wynik
(1321 z 66 tys. tytulow, zero roznic) w 7 us na wiersz.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from typing import NamedTuple

from sqlalchemy import Text, any_, exists, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

FILTERS = frozenset({"lgbt"})

# Slowa jednoznaczne: wystarczy jako osobny czlon sluga (oddzielony myslnikiem).
_LGBT_WORDS = (
    "trans|transgender|transgenders|transsexual|transsexuals|shemale|shemales|tranny|trannies|"
    "tgirl|tgirls|t-girl|t-girls|ladyboy|ladyboys|ts|futa|futanari|gay|gays|twink|twinks|"
    "femboy|femboys|sissy|sissies|crossdresser|crossdressers|crossdressing"
)
_LGBT_RE = re.compile(rf"(^|-)({_LGBT_WORDS})(-|$)")
_BI_RE = re.compile(r"(^|-)(bisexual|bisex|bi)(-|$)")
# Tytul (title_normalized: male litery i cyfry, interpunkcja zamieniona na spacje, "T-Girl"
# to "t girl"). Samo "bi" w tytule jest zbyt niejednoznaczne, wiec tylko pelne slowa.
_TITLE_WORDS = frozenset(
    (
        "trans|transgender|transgenders|transsexual|transsexuals|shemale|shemales|tranny|trannies|"
        "tgirl|tgirls|ladyboy|ladyboys|ts|futa|futanari|gay|gays|twink|twinks|femboy|femboys|"
        "sissy|sissies|crossdresser|crossdressers|crossdressing|bisexual|bisex"
    ).split("|")
)
_TITLE_PHRASES = ("t girl", "t girls")
# Slowa bez innego znaczenia lapiemy tez sklejone ("annalovesshemale", "ShemaleDream",
# "bigcockshemalegangbang"); "trans", "gay", "ts" i "tgirl" tylko osobno, bo
# "transforms" i "hotgirl" daja falszywe trafienia.
_GLUED = (
    "shemale", "tranny", "trannie", "ladyboy", "futanari", "transsexual", "transgender", "femboy",
    "crossdress", "transangels", "transsensual", "transfixed",
)
_GLUED_RE = re.compile("|".join(_GLUED))
_TTL_S = 3600.0

_cache: dict = {"at": 0.0, "ids": None, "refreshing": False}
_lock = threading.Lock()


def is_lgbt_slug(slug: str | None) -> bool:
    s = (slug or "").lower()
    if _LGBT_RE.search(s) or _GLUED_RE.search(s):
        return True
    return bool(_BI_RE.search(s)) and "lesbian" not in s


def is_lgbt_title(title_normalized: str | None) -> bool:
    """Lustro warunku SQL na tytule (_title_hit i _title_sql; testy i diagnostyka)."""
    t = title_normalized or ""
    return (
        not _TITLE_WORDS.isdisjoint(t.split(" "))
        or any(g in t for g in _GLUED)
        or any(f" {p} " in f" {t} " for p in _TITLE_PHRASES)
    )


def _title_params() -> dict:
    return {
        "title_words": sorted(_TITLE_WORDS),
        "title_glued": [f"%{g}%" for g in _GLUED],
        "title_phrases": [f"% {p} %" for p in _TITLE_PHRASES],
    }


def _title_sql(col: str) -> str:
    """Ten sam warunek w surowym SQL (lista filmow w tle), parametry z _title_params()."""
    return (
        f"(string_to_array({col}, ' ') && CAST(:title_words AS text[])"
        f" OR {col} LIKE ANY (CAST(:title_glued AS text[]))"
        f" OR (' ' || {col} || ' ') LIKE ANY (CAST(:title_phrases AS text[])))"
    )


def _title_hit(col):
    p = _title_params()
    return or_(
        func.string_to_array(col, " ", type_=ARRAY(Text)).overlap(literal(p["title_words"], ARRAY(Text))),
        col.like(any_(literal(p["title_glued"], ARRAY(Text)))),
        func.concat(" ", col, " ").like(any_(literal(p["title_phrases"], ARRAY(Text)))),
    )


class LgbtIds(NamedTuple):
    tags: list[uuid.UUID]
    performers: list[uuid.UUID]
    # Studia, ktorych filmy w co najmniej 70% maja tagi z grupy (Grooby, Hot Hot Trans, Bi Empire;
    # 42 studia 20.11.2026). Czesc filmow takich studiow nie ma zadnego tagu ani slowa w
    # tytule (William Higgins: 6 z 19 otagowanych), wiec chowamy studio w calosci.
    studios: list[uuid.UUID]


_STUDIO_MIN_ITEMS = 5
_STUDIO_MIN_SHARE = 0.7


def _load_ids(session: Session) -> LgbtIds:
    from app.models.performer import Gender, Performer
    from app.models.tag import Tag

    # Wstepne zawezenie w SQL (ten sam wzorzec, skladnia Postgresa), ostateczne w Pythonie.
    rows = session.execute(
        select(Tag.id, Tag.slug).where(
            Tag.slug.op("~")(rf"(^|-)({_LGBT_WORDS}|bisexual|bisex|bi)(-|$)|{_GLUED_RE.pattern}")
        )
    ).all()
    tag_ids = [tid for tid, slug in rows if is_lgbt_slug(slug)]
    perf_ids = list(
        session.scalars(
            select(Performer.id).where(
                Performer.gender.in_([Gender.transgender_female, Gender.transgender_male])
            )
        )
    )
    # Udzial filmow z tagiem z grupy per studio; zlaczenie przez unnest zamiast = ANY po
    # 1,3 mln movie_tags (0,3 s zamiast 3,3 s, pomiar 20.11.2026).
    studio_ids = list(
        session.execute(
            text(
                """
                WITH ids AS (SELECT unnest(CAST(:ids AS uuid[])) AS id),
                tagged AS (
                    SELECT DISTINCT mt.movie_id FROM movie_tags mt JOIN ids ON ids.id = mt.tag_id
                )
                SELECT m.studio_id FROM movies m
                LEFT JOIN tagged t ON t.movie_id = m.id
                WHERE m.studio_id IS NOT NULL
                GROUP BY m.studio_id
                HAVING count(*) >= :min_items AND avg((t.movie_id IS NOT NULL)::int) >= :share
                """
            ),
            {"ids": [str(t) for t in tag_ids], "min_items": _STUDIO_MIN_ITEMS, "share": _STUDIO_MIN_SHARE},
        ).scalars()
    ) if tag_ids else []
    return LgbtIds(tag_ids, perf_ids, studio_ids)


def _store(ids) -> None:
    with _lock:
        _cache.update(at=time.monotonic(), ids=ids)


def _refresh() -> None:
    from app.db import session_scope

    try:
        with session_scope() as s:
            ids = _load_ids(s)
            _store(ids)
            _store_movies(s, ids)
    except Exception:  # pragma: no cover - obronnie, zostaje stara lista
        log.warning("content_filters: odswiezenie listy nieudane", exc_info=True)
    finally:
        with _lock:
            _cache["refreshing"] = False


_MOVIES_TTL_S = 600.0
_movies: dict = {"at": 0.0, "refreshing": False}


def _store_movies(session: Session, ids: LgbtIds) -> None:
    """Filmy z grupy do content_filter_movies (migracja 0065). Kilka procesow API liczy to samo,
    wiec blokada na czas transakcji; wynik jest ten sam, kolejnosc bez znaczenia."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('content_filter_movies'))"))
    session.execute(
        text(
            """
            CREATE TEMP TABLE _cfm ON COMMIT DROP AS
            SELECT m.id FROM movies m WHERE """
            + _title_sql("m.title_normalized")
            + """
            UNION SELECT mt.movie_id FROM movie_tags mt
                JOIN unnest(CAST(:tags AS uuid[])) AS t(id) ON t.id = mt.tag_id
            UNION SELECT mp.movie_id FROM movie_performers mp
                JOIN unnest(CAST(:perfs AS uuid[])) AS p(id) ON p.id = mp.performer_id
            UNION SELECT m.id FROM movies m WHERE m.studio_id = ANY(CAST(:studios AS uuid[]))
            """
        ),
        {
            **_title_params(),
            "tags": [str(x) for x in ids.tags],
            "perfs": [str(x) for x in ids.performers],
            "studios": [str(x) for x in ids.studios],
        },
    )
    session.execute(
        text(
            "INSERT INTO content_filter_movies (name, movie_id) SELECT 'lgbt', id FROM _cfm "
            "ON CONFLICT DO NOTHING"
        )
    )
    session.execute(
        text(
            "DELETE FROM content_filter_movies c WHERE c.name = 'lgbt' "
            "AND NOT EXISTS (SELECT 1 FROM _cfm WHERE _cfm.id = c.movie_id)"
        )
    )
    session.commit()
    with _lock:
        _movies["at"] = time.monotonic()


def _refresh_movies() -> None:
    from app.db import session_scope

    try:
        with session_scope() as s:
            _store_movies(s, lgbt_ids(s))
    except Exception:  # pragma: no cover
        log.warning("content_filters: lista filmow nieudana", exc_info=True)
    finally:
        with _lock:
            _movies["refreshing"] = False


def _maybe_refresh_movies() -> None:
    """Nowe filmy co 10 min (tagi i obsada nowego filmu nie czekaja godziny na liste id)."""
    with _lock:
        if _movies["refreshing"] or time.monotonic() - _movies["at"] < _MOVIES_TTL_S:
            return
        _movies["refreshing"] = True
    threading.Thread(target=_refresh_movies, daemon=True, name="content-filter-movies").start()


def _refresh_async() -> None:
    with _lock:
        if _cache["refreshing"]:
            return
        _cache["refreshing"] = True
    threading.Thread(target=_refresh, daemon=True, name="content-filters").start()


def warm() -> None:
    """Start API: lista w tle, zeby pierwsza osoba z filtrem nie czekala 4 s."""
    _refresh_async()


def lgbt_ids(session: Session) -> LgbtIds:
    with _lock:
        ids = _cache["ids"]
        stale = ids is None or time.monotonic() - _cache["at"] >= _TTL_S
    if ids is not None:
        if stale:
            _refresh_async()
        return ids
    # Zaraz po starcie, zanim warm skonczyl: raz synchronicznie.
    ids = _load_ids(session)
    _store(ids)
    return ids


def _uuid_array(values: list[uuid.UUID]):
    return literal(values, ARRAY(UUID(as_uuid=True)))


def _not_in_studios(studio_col, studio_ids: list[uuid.UUID]):
    # Bez studia (NULL) zostaje: NOT (NULL = ANY) to NULL i chowalby kazda scene bez studia.
    return studio_col.is_(None) | ~(studio_col == any_(_uuid_array(studio_ids)))


# Sceny z grupy (24.11.2026, GOON-D6): lista w content_filter_scenes, liczona przez workera. Warunki
# na zywo (tytul, tablice ok. 1700 tagow i 2600 osob w podzapytaniu po kazdej scenie) kosztowaly
# 25-40 s na liczniku "+N" w ulubionych przy filmografii 268 tys. scen, a w nocy, pod obciazeniem,
# ponad 120 s. Podzapytania zostawione na zywo dla nowych scen (OR z data dodania) psuly z kolei
# szacunki planera: wybieral petle po indeksach i liczyl 140 s. Dlatego na zywo zostaje tylko tytul
# scen nowszych od `scenes_at` (content_filter_state), a tagi i obsade nowych scen worker dopisuje
# co kilka minut. Nowa scena z tagiem z grupy, ale bez slowa w tytule, moze byc widoczna do
# kilku minut.
_SCENES_MARGIN = "1 hour"  # zapas na transakcje ingestu, ktore zaczely sie przed przeliczeniem
_STATE_TTL_S = 60.0
_scene_state: dict = {"at": 0.0, "since": None}


def _scene_sql_params(ids: LgbtIds) -> dict:
    return {
        **_title_params(),
        "tags": [str(x) for x in ids.tags],
        "perfs": [str(x) for x in ids.performers],
        "studios": [str(x) for x in ids.studios],
    }


def refresh_scene_table(session: Session, *, full: bool = False) -> int:
    """Uzupelnia content_filter_scenes (migracja 0067); zwraca liczbe dopisanych albo, przy `full`,
    wszystkich scen z grupy. Pelne przeliczenie ok. 25 s (glownie tytuly wszystkich scen) i
    usuwa sceny, ktore z grupy wypadly; zwykle bierze tylko sceny od ostatniej granicy. Granica
    `scenes_at` liczona od now(), czyli poczatku transakcji, przed odczytem scen."""
    session.execute(text("SELECT pg_advisory_xact_lock(hashtext('content_filter_scenes'))"))
    since = session.execute(
        text("SELECT scenes_at FROM content_filter_state WHERE name = 'lgbt'")
    ).scalar_one_or_none()
    if full or since is None:
        ids = _load_ids(session)
        _store(ids)
        session.execute(
            text(
                """
                CREATE TEMP TABLE _cfs ON COMMIT DROP AS
                SELECT st.scene_id AS id FROM scene_tags st
                    JOIN unnest(CAST(:tags AS uuid[])) AS t(id) ON t.id = st.tag_id
                UNION SELECT sp.scene_id FROM scene_performers sp
                    JOIN unnest(CAST(:perfs AS uuid[])) AS p(id) ON p.id = sp.performer_id
                UNION SELECT s.id FROM scenes s WHERE s.studio_id = ANY(CAST(:studios AS uuid[]))
                UNION SELECT s.id FROM scenes s WHERE """
                + _title_sql("s.title_normalized")
            ),
            _scene_sql_params(ids),
        )
        session.execute(text("ANALYZE _cfs"))
        session.execute(
            text(
                "INSERT INTO content_filter_scenes (name, scene_id) SELECT 'lgbt', id FROM _cfs "
                "ON CONFLICT DO NOTHING"
            )
        )
        session.execute(
            text(
                "DELETE FROM content_filter_scenes c WHERE c.name = 'lgbt' "
                "AND NOT EXISTS (SELECT 1 FROM _cfs WHERE _cfs.id = c.scene_id)"
            )
        )
        n = session.execute(text("SELECT count(*) FROM _cfs")).scalar_one()
    else:
        n = session.execute(
            text(
                """
                INSERT INTO content_filter_scenes (name, scene_id)
                SELECT 'lgbt', s.id FROM scenes s
                WHERE s.created_at >= :since AND ("""
                + _title_sql("s.title_normalized")
                + """
                    OR s.studio_id = ANY(CAST(:studios AS uuid[]))
                    OR EXISTS (SELECT 1 FROM scene_tags st
                               WHERE st.scene_id = s.id AND st.tag_id = ANY(CAST(:tags AS uuid[])))
                    OR EXISTS (SELECT 1 FROM scene_performers sp
                               WHERE sp.scene_id = s.id AND sp.performer_id = ANY(CAST(:perfs AS uuid[]))))
                ON CONFLICT DO NOTHING
                """
            ),
            {**_scene_sql_params(lgbt_ids(session)), "since": since},
        ).rowcount
    session.execute(
        text(
            "INSERT INTO content_filter_state (name, scenes_at) VALUES ('lgbt', now() - CAST(:margin AS interval)) "
            "ON CONFLICT (name) DO UPDATE SET scenes_at = EXCLUDED.scenes_at"
        ),
        {"margin": _SCENES_MARGIN},
    )
    session.commit()
    return int(n)


def _scenes_since(session: Session):
    """Granica z content_filter_state (cache na minute; starsza granica tylko poszerza sprawdzanie
    tytulu na zywo). None: tabela jeszcze nie przeliczona albo przed migracja 0067."""
    from sqlalchemy.exc import DBAPIError

    with _lock:
        if time.monotonic() - _scene_state["at"] < _STATE_TTL_S:
            return _scene_state["since"]
    try:
        with session.begin_nested():
            since = session.execute(
                text("SELECT scenes_at FROM content_filter_state WHERE name = 'lgbt'")
            ).scalar_one_or_none()
    except DBAPIError:
        log.warning("content_filters: brak content_filter_state, filtr scen na zywo", exc_info=True)
        since = None
    with _lock:
        _scene_state.update(at=time.monotonic(), since=since)
    return since


def lgbt_clauses(session: Session) -> list:
    """Warunki WHERE na Scene: scena spoza content_filter_scenes, a nowsza od granicy dodatkowo bez
    slow z grupy w tytule. Przed pierwszym przeliczeniem tabeli wszystko na zywo (_live_clauses).
    """
    from sqlalchemy import column, table

    from app.models.scene import Scene

    since = _scenes_since(session)
    if since is None:
        return _live_clauses(lgbt_ids(session))
    cfs = table("content_filter_scenes", column("name"), column("scene_id"))
    return [
        ~exists(
            select(1)
            .select_from(cfs)
            .where(cfs.c.name == "lgbt", cfs.c.scene_id == Scene.id)
            .correlate(Scene)
        ),
        or_(Scene.created_at < since, ~_title_hit(Scene.title_normalized)),
    ]


def _live_clauses(ids: LgbtIds) -> list:
    """Filtr liczony na scenie: bez slow z grupy w tytule, bez tagow z grupy, bez osob trans i
    bez studiow z grupy.

    Podzapytania na aliasach scene_tags i scene_performers: gdy zewnetrzne zapytanie samo
    laczy te tabele (licznik "+N" w ulubionych, strona aktorki, lista tagu), SQLAlchemy
    korelowal je z zewnetrznymi i podzapytanie zostawalo bez FROM (InvalidRequestError,
    500 na /favorites u osob z filtrem, zgloszenia fd0470dd i 39d71730, 19.11.2026).
    """
    from sqlalchemy.orm import aliased

    from app.models.scene import Scene, ScenePerformer, SceneTag

    out: list = [~_title_hit(Scene.title_normalized)]
    if ids.tags:
        st = aliased(SceneTag)
        out.append(
            ~exists(
                select(1)
                .select_from(st)
                .where(st.scene_id == Scene.id, st.tag_id == any_(_uuid_array(ids.tags)))
                .correlate(Scene)
            )
        )
    if ids.performers:
        sp = aliased(ScenePerformer)
        out.append(
            ~exists(
                select(1)
                .select_from(sp)
                .where(sp.scene_id == Scene.id, sp.performer_id == any_(_uuid_array(ids.performers)))
                .correlate(Scene)
            )
        )
    if ids.studios:
        out.append(_not_in_studios(Scene.studio_id, ids.studios))
    return out


def lgbt_movie_clauses(session: Session) -> list:
    """Filmy (zakladka Movies, filmy aktorki i studia; prosba Jana 20.11.2026): lista z
    content_filter_movies (tagi, obsada, studio, tytul; co 10 min) i na zywo studio, zeby swiezy
    film studia z grupy nie czekal na odswiezenie. Tagi, obsada i wyrazenie na tytule w samym
    zapytaniu kazaly planerowi czytac wszystkie 106 tys. filmow przed sortowaniem: 1,5 s zamiast
    0,15 s na strone. Nowy film ze slowem z grupy w tytule moze byc widoczny do 10 minut."""
    from sqlalchemy import column, table

    from app.models.movie import Movie

    _maybe_refresh_movies()
    cfm = table("content_filter_movies", column("name"), column("movie_id"))
    ids = lgbt_ids(session)
    out: list = [
        ~exists(
            select(1)
            .select_from(cfm)
            .where(cfm.c.name == "lgbt", cfm.c.movie_id == Movie.id)
            .correlate(Movie)
        ),
    ]
    if ids.studios:
        out.append(_not_in_studios(Movie.studio_id, ids.studios))
    return out
