"""Jednorazowe przeniesienie pelnych filmow z tubow do zakladki Filmy (OK Jana 23.11.2026).

Tuby wrzucaja cale filmy DVD jako zwykle "sceny" (70 min i wiecej, bez dopasowania w TPDB
ani StashDB jako scena). Ten skrypt szuka ich w TPDB /movies i dla pewnych trafien:
  - tworzy film z danymi TPDB (obsada, tagi, studio, okladka) albo dolacza do istniejacego,
  - daje filmowi zrodla odtwarzania sceny (origin `tube:...`, gra je ten sam ekstraktor,
    app/api/playback.py `_resolve_tube_source`),
  - chowa scene: jej zrodla dostaja dead_at z dead_reason `moved-to-movie:<id filmu>`.

Proba na 500 scenach (22.11): 26 pewnych, 7 niejednoznacznych; dlugosc z TPDB zgadza sie
zwykle co do minuty (ten sam plik), wiec to glowny sygnal. Bledy proby ("Italian Classic" ->
"Classic", "Schulmadchen - Goren ficken" -> "Schulmadchen") odcinaja reguly w `_decide`.

Postep i cofniecie: tabela movies_from_scenes_20261123 (kazda scena raz, z wynikiem).
Cofniecie: scripts/movies_from_long_scenes.py --rollback.

    python3 scripts/movies_from_long_scenes.py [--limit N] [--workers 4] [--dry-run]
"""
from __future__ import annotations

import argparse
import logging
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from rapidfuzz import fuzz
from sqlalchemy import select, text

from app.connectors.tpdb import TPDBConnector, _parse_movie
from app.db import session_scope
from app.enrich.tpdb_movies import _cand_performer_names, _cand_year, apply_tpdb_movie
from app.models.movie import Movie, MovieExternalRef
from app.models.source import Source, SourceKind
from app.normalize.movies import normalize_movie
from app.normalize.text import normalize
from app.resolve.movie_resolver import _create_canonical
from app.resolve.movie_score import _roman_to_arabic, _series_number
from app.verticals import ALL_VERTICAL_ORIGINS

log = logging.getLogger("movies_from_scenes")

TABLE_BASE = "movies_from_scenes_20261123"
#: Przebieg probny pisze do osobnej tabeli (_dry), zeby nie oznaczac scen jako przerobionych.
TABLE = TABLE_BASE
MOVED_PREFIX = "moved-to-movie:"
MIN_SEC = 4200

JAV = re.compile(
    r"\b[A-Z]{2,6}-?\d{3,5}\b|[぀-ヿ一-鿿]|\bjav\b|japanese|uncensored|\bmosaic\b", re.I)
CAM = re.compile(
    r"\b(19|20)\d\d[ ._/-]\d\d[ ._/-]\d\d\b|\b\d\d[ ._/-]\d\d[ ._/-](19|20)\d\d\b|webcam|cam ?show|camwhow"
    r"|c@m|\bstream\b|chaturbate|babestation|onlyfans|\bleak|compilation|\bpmv\b|\bvr\b", re.I)
JUNK = re.compile(
    r"\b(full ?movie|full ?film|film complet|dvd ?rip|dvd|web-?rip|webrip|hd|sd|1080p|720p|480p|4k|uhd"
    r"|german|deutsch|french|francais|italian|italiano|spanish|english|uncut|complete|remastered"
    r"|xxx|porn ?movie|mp4|vsex)\b|\(18\+\)|\(\s*\)", re.I)
FULL_MARK = re.compile(
    r"\bfull\s+(?:adult\s+|porn\s+|length\s+|xxx\s+|vintage\s+)?(?:movie|film)\b", re.I)
YEAR = re.compile(r"[\(\[]\s*((?:19|20)\d\d)\s*[\)\]]|\b((?:19[6-9]|20[0-2])\d)\s*$")
MAX_WORDS = 9


@dataclass
class Variant:
    q: str
    kind: str  # full | before_full | suffix | prefix | colon


@dataclass
class Scene:
    id: uuid.UUID
    title: str
    duration: int
    perfs: set[str] = field(default_factory=set)


def variants(title: str) -> tuple[list[Variant], int | None]:
    t = title.translate(str.maketrans({chr(0x2013): "-", chr(0x2014): "-", chr(0xA0): " "}))
    if t.count(".") >= 2 and t.count(" ") <= 1:
        t = re.sub(r"[._]+", " ", t)  # nazwa wydania: Fur.Trade.XXX.720p.WEBRip
    before_full = FULL_MARK.split(t)[0].strip() if FULL_MARK.search(t) else None
    t = FULL_MARK.sub(" ", t)
    m = YEAR.search(t)
    year = int(m.group(1) or m.group(2)) if m else None

    def _clean(v: str) -> str:
        v = YEAR.sub(" ", v)
        v = JUNK.sub(" ", v)
        v = re.sub(r"[#|\[\]{}_]+", " ", v)
        v = re.sub(r"\bvol\.?\s*(\d+)", r"\1", v, flags=re.I)
        return re.sub(r"\s+", " ", v).strip(" .-:,")

    t = _clean(t)
    out = [Variant(t, "full")]
    if before_full:
        out.append(Variant(_clean(before_full), "before_full"))
    if " - " in t:
        a, b = t.split(" - ", 1)
        out += [Variant(b.strip(), "suffix"), Variant(a.strip(), "prefix")]
    if ":" in t:
        out.append(Variant(t.split(":", 1)[1].strip(), "colon"))
    seen: set[str] = set()
    res: list[Variant] = []
    for v in out:
        q = re.sub(r"\s+", " ", v.q).strip(" .-:,")
        key = q.lower()
        if len(q) >= 5 and len(q.split()) <= MAX_WORDS and key not in seen:
            seen.add(key)
            res.append(Variant(q, v.kind))
    return res[:3], year


def _decide(scene: Scene, v: Variant, year: int | None, cands: list[dict]) -> tuple[str, dict | None, str]:
    """Zwraca (wynik, payload, opis). Wynik: confident | ambiguous | none."""
    qn = normalize(v.q)
    single = len(qn.split()) == 1
    strong = []
    for raw in cands:
        cn = normalize(raw.get("title") or "")
        if fuzz.token_sort_ratio(qn, cn) / 100 < 0.92:
            continue
        if _series_number(_roman_to_arabic(qn)) != _series_number(_roman_to_arabic(cn)):
            continue
        cy = _cand_year(raw)
        if year and cy and abs(year - cy) > 1:
            continue
        dt = raw.get("duration") or 0
        dt = dt if dt > 60 else 0
        diff = abs(scene.duration - dt) if dt else None
        ov = len(scene.perfs & _cand_performer_names(raw))
        tight = diff is not None and diff <= max(150, 0.02 * dt)
        ok = (
            tight
            or (diff is not None and diff <= 0.12 * dt and ov >= 1)
            or (diff is None and ov >= 2)
        )
        # Pierwsza czesc przed " - " bywa nazwa serwisu ("Casting Couch-HD - ..."), a jedno
        # slowo pasuje do wielu filmow: tu wymagamy obsady albo dlugosci co do minuty.
        if v.kind == "prefix" and ov < 1:
            ok = False
        if single and ov < 1 and not (diff is not None and diff <= 60):
            ok = False
        if ok:
            strong.append((ov, diff if diff is not None else 10**6, raw))
    if not strong:
        return "none", None, ""
    strong.sort(key=lambda x: (-x[0], x[1]))
    ov, diff, raw = strong[0]
    if len(strong) > 1:
        ov2, diff2, _ = strong[1]
        if ov2 == ov and abs(diff2 - diff) < 60:
            return "ambiguous", raw, f"{len(strong)} kandydatow"
    return "confident", raw, f"{v.kind} ov={ov} diff={diff}"


def match_scene(conn: TPDBConnector, scene: Scene) -> tuple[str, dict | None, str]:
    vs, year = variants(scene.title)
    if not vs:
        return "skip_title", None, ""
    last = ("no_match", None, "")
    for v in vs:
        try:
            cands = conn.search_movies(v.q[:60], per_page=30)
        except Exception as e:  # noqa: BLE001
            return "error", None, str(e)[:200]
        res, raw, why = _decide(scene, v, year, cands)
        if res == "confident":
            return res, raw, why
        if res == "ambiguous":
            last = (res, raw, why)
    return last


def ensure_table() -> None:
    with session_scope() as db:
        db.execute(text(f"""
            create table if not exists {TABLE} (
              scene_id uuid primary key,
              status text not null,
              movie_id uuid,
              created_movie boolean,
              tpdb_id text,
              detail text,
              processed_at timestamptz not null default now()
            )"""))


def load_candidates(limit: int) -> list[Scene]:
    with session_scope() as db:
        db.execute(text("set local statement_timeout = '900s'"))
        rows = db.execute(text(f"""
            select s.id, s.title, s.duration_sec
            from scenes s
            where s.duration_sec >= :min
              and exists (select 1 from playback_sources ps where ps.scene_id = s.id and ps.dead_at is null)
              and not exists (select 1 from playback_sources ps where ps.scene_id = s.id
                              and ps.dead_at is null and ps.origin = any(:vert))
              and not exists (select 1 from scene_external_refs r join sources so on so.id = r.source_id
                              where r.scene_id = s.id and so.name in ('tpdb', 'stashdb'))
              and not exists (select 1 from {TABLE} t where t.scene_id = s.id)
            order by s.id
            limit :limit"""), {"min": MIN_SEC, "vert": list(ALL_VERTICAL_ORIGINS), "limit": limit}).all()
        scenes = [Scene(r.id, r.title or "", r.duration_sec) for r in rows]
        ids = [s.id for s in scenes]
        perf: dict[uuid.UUID, set[str]] = {}
        for i in range(0, len(ids), 5000):
            for sid, name in db.execute(text("""
                    select sp.scene_id, p.name_normalized from scene_performers sp
                    join performers p on p.id = sp.performer_id where sp.scene_id = any(:ids)"""),
                    {"ids": ids[i:i + 5000]}).all():
                perf.setdefault(sid, set()).add(name)
        for s in scenes:
            s.perfs = perf.get(s.id, set())
    return scenes


def _existing_target(db, raw: dict, scene: Scene, src_id: uuid.UUID) -> uuid.UUID | None:
    """Nasz film z tym UUID TPDB, albo film bez refu TPDB o tym samym tytule i dlugosci."""
    mid = db.execute(select(MovieExternalRef.movie_id).where(
        MovieExternalRef.source_id == src_id, MovieExternalRef.external_id == str(raw["id"]))).scalar()
    if mid:
        return mid
    return db.execute(text("""
        select m.id from movies m
        where m.title_normalized = :t and m.duration_sec is not null
          and abs(m.duration_sec - :d) <= 180
          and not exists (select 1 from movie_external_refs r where r.movie_id = m.id and r.source_id = :src)
        order by m.created_at limit 1"""),
        {"t": normalize(raw.get("title") or ""), "d": scene.duration, "src": src_id}).scalar()


def apply_match(scene: Scene, raw: dict, why: str, src_id: uuid.UUID, dry: bool) -> str:
    with session_scope() as db:
        target = _existing_target(db, raw, scene, src_id)
        created = target is None
        if dry:
            db.execute(text(f"insert into {TABLE} (scene_id, status, created_movie, tpdb_id, detail) "
                            "values (:s, 'dry', :c, :t, :d) on conflict do nothing"),
                       {"s": scene.id, "c": created, "t": str(raw["id"]), "d": f"{raw.get('title')} | {why}"})
            return "dry"
        if created:
            rm = _parse_movie(raw)
            if rm is None:
                return "bad_payload"
            norm = normalize_movie(rm)
            movie = _create_canonical(db, norm=norm, studio_id=None)
            if not movie.duration_sec:
                movie.duration_sec = scene.duration
        else:
            movie = db.get(Movie, target)
        movie, _outcome = apply_tpdb_movie(db, movie, raw, source_id=src_id)
        db.flush()
        moved = db.execute(text("""
            insert into movie_playback_sources
              (id, movie_id, origin, page_url, embed_url, quality, duration_sec, thumbnail_url,
               animated_thumbnail_url, last_seen_at)
            select gen_random_uuid(), :m, ps.origin, ps.page_url, ps.embed_url, ps.quality,
                   coalesce(ps.duration_sec, :d), ps.thumbnail_url, ps.animated_thumbnail_url, now()
            from playback_sources ps
            where ps.scene_id = :s and ps.dead_at is null and ps.origin like 'tube:%'
            on conflict (origin, page_url) do nothing"""),
            {"m": movie.id, "s": scene.id, "d": scene.duration}).rowcount
        if not moved:
            db.rollback()
            return "no_sources"
        db.execute(text("""
            update playback_sources set dead_at = now(), dead_reason = :r
            where scene_id = :s and dead_at is null and origin like 'tube:%'"""),
            {"s": scene.id, "r": f"{MOVED_PREFIX}{movie.id}"})
        db.execute(text(f"insert into {TABLE} (scene_id, status, movie_id, created_movie, tpdb_id, detail) "
                        "values (:s, 'moved', :m, :c, :t, :d) on conflict (scene_id) do update set "
                        "status = 'moved', movie_id = :m, created_movie = :c, tpdb_id = :t, detail = :d"),
                   {"s": scene.id, "m": movie.id, "c": created, "t": str(raw["id"]),
                    "d": f"{raw.get('title')} | {why}"[:500]})
    return "moved"


def record(scene_id: uuid.UUID, status: str, detail: str = "") -> None:
    with session_scope() as db:
        db.execute(text(f"insert into {TABLE} (scene_id, status, detail) values (:s, :st, :d) "
                        "on conflict (scene_id) do nothing"),
                   {"s": scene_id, "st": status, "d": detail[:500]})


def run(limit: int, workers: int, dry: bool) -> None:
    ensure_table()
    scenes = load_candidates(limit)
    log.info("kandydatow %d", len(scenes))
    with session_scope() as db:
        src_id = db.execute(select(Source.id).where(Source.kind == SourceKind.tpdb)).scalar_one()
    conn = TPDBConnector()
    stats: dict[str, int] = {}
    lock = threading.Lock()

    def classify(s: Scene):
        if JAV.search(s.title):
            return s, "skip_jav", None, ""
        if CAM.search(s.title):
            return s, "skip_cam", None, ""
        res, raw, why = match_scene(conn, s)
        return s, res, raw, why

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, (s, res, raw, why) in enumerate(pool.map(classify, scenes), 1):
            try:
                if res == "confident":
                    out = apply_match(s, raw, why, src_id, dry)
                elif res == "error":
                    out = "error"  # bez zapisu: nastepny przebieg sprobuje jeszcze raz
                else:
                    detail = f"{(raw or {}).get('title')} | {why}" if res == "ambiguous" else ""
                    record(s.id, res, detail)
                    out = res
            except Exception as e:  # noqa: BLE001
                log.warning("scena %s: %s", s.id, e)
                out = "write_error"
            with lock:
                stats[out] = stats.get(out, 0) + 1
            if n % 500 == 0:
                rate = n / max(1.0, time.monotonic() - t0)
                log.info("%d/%d (%.1f/s) %s", n, len(scenes), rate, stats)
    log.info("koniec %s", stats)


def rollback() -> None:
    """Przywraca sceny i usuwa to, co skrypt dodal. Filmy utworzone przez skrypt znikaja,
    gdy nie maja juz innych zrodel (np. dolaczonych pozniej z mangoporn)."""
    with session_scope() as db:
        n1 = db.execute(text(f"""
            delete from movie_playback_sources mps using {TABLE} t, playback_sources ps
            where t.status = 'moved' and ps.scene_id = t.scene_id
              and ps.dead_reason like '{MOVED_PREFIX}%'
              and mps.origin = ps.origin and mps.page_url = ps.page_url""")).rowcount
        n2 = db.execute(text(f"""
            update playback_sources set dead_at = null, dead_reason = null
            where dead_reason like '{MOVED_PREFIX}%'""")).rowcount
        n3 = db.execute(text(f"""
            delete from movies m using {TABLE} t
            where t.status = 'moved' and t.created_movie and m.id = t.movie_id
              and not exists (select 1 from movie_playback_sources x where x.movie_id = m.id)""")).rowcount
        db.execute(text(f"update {TABLE} set status = 'rolled_back' where status = 'moved'"))
    log.info("cofniete: zrodla filmow %d, zrodla scen %d, filmy %d", n1, n2, n3)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=200_000)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--rollback", action="store_true")
    a = ap.parse_args()
    global TABLE
    TABLE = TABLE_BASE + ("_dry" if a.dry_run else "")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if a.rollback:
        rollback()
    else:
        run(a.limit, a.workers, a.dry_run)


if __name__ == "__main__":
    main()
