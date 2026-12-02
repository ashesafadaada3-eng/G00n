"""Ratunek dla scen, ktorych strona na hqporner zniknela: zrodlo z pornoflix.com (2026-11-02).

pornoflix to lustro hqporner: te same tytuly co do literowki (slug `when-the-sun-goes-gown`)
i ten sam hoster mydaddy. Stan 2026-11-02: 24,5 tys. z 63 tys. zrodel hqporner martwych,
19,5 tys. z nich ma odpowiednik na pornoflix, 17 tys. scen nie mialo zadnego innego zywego
zrodla.

Dopasowanie po kluczu tytulu ze sluga (`normalize`), tylko gdy klucz jest jednoznaczny po
obu stronach (sluge typu `teensexmovs` powtarzaja sie na hqporner dziesiatki razy).
Dlugosc z JSON-LD pornoflix porownujemy z dlugoscia zrodla hqporner, a gdy tej brak, z
dlugoscia sceny: probka 60 par dala zgodnosc co do sekundy tam, gdzie zrodlo ja znalo,
a wszystkie rozjazdy przy dlugosci sceny byly scenami sklejonymi z kilku filmow. Brak
obu dlugosci (polowa martwych) przepuszczamy na samym tytule.

Ratujemy tylko zrodla oznaczone jako skasowane na hqporner (404). Inne powody to decyzje:
8-minutowy skrot studia (pornoflix ma ten sam skrot) albo scena ukryta przez usera.

Scenie bez dlugosci wpisujemy dlugosc z pornoflix, bo bez niej wypada z feedu
(duration_backfill.py), ale tylko gdy scena ma jedno zrodlo hqporner, inaczej moze to
byc zlepek kilku filmow.

Obsada (od 2026-11-02): martwe sceny hqporner mialy glownie smieci z luznego wyszukiwania
po nazwisku („Step Siblings Caught", „Quiver", „Break Her In"). pornoflix podaje obsade ze
strony hqporner (probka 25 zywych scen: 24 identyczne), wiec dopinamy ja tak, jak zrobilby
ingest hqporner (ten sam external_id `hqpornercom:performer:<slug>`). Gdy scena nie ma
innych zrodel niz hqporner i pornoflix, zdejmujemy tez przypisania od scraperow spoza tej
listy. Kanonu (TPDB, StashDB) nie ruszamy. Obie strony podaja tylko aktorki, wiec mezczyzna
od scrapera zostaje tylko z pelnym nazwiskiem w tytule. Kazda zmiana trafia do tabeli
`pornoflix_cast_log` (cofniecie). Tytul „Oops, page not found!" (strona hqporner byla 404 juz
przy imporcie) zamieniamy na tytul z pornoflix, stary zostaje w `pornoflix_title_fix`.

Pelny przebieg po zaleglosciach: `python3 -m app.scheduler.pornoflix_rescue --all`, obsada
juz dopietych: `--cast`. Scheduler bierze tylko swiezo oznaczone martwe (ostatnie dni).
"""
from __future__ import annotations

import argparse
import collections
import html as html_lib
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.connectors.base import RawPerformer
from app.connectors.direct_scrapers import SCRAPER_SOURCE_NAME
from app.db import session_scope
from app.normalize.scenes import normalize_performer
from app.normalize.text import normalize, person_named_in, slugify
from app.resolve.gates import TRAILER_8MIN_SEC
from app.resolve.performer_resolver import resolve_performer

log = logging.getLogger(__name__)

ORIGIN = "tube:pornoflixcom"
_SITEMAP_URL = "https://pornoflix.com/sitemap/videos/0"
_HQ_SLUG_RE = re.compile(r"/hdporn/\d+-([^/.]+)\.html")
_DURATION_RE = re.compile(r'"duration"\s*:\s*"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?"')
_OG_IMAGE_RE = re.compile(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"')
_STAR_RE = re.compile(r'<a[^>]+href="/pornstar/([a-z0-9\-_]+)"[^>]*>(.*?)</a>', re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_NAME_RE = re.compile(r'"@type"\s*:\s*"VideoObject"\s*,\s*"name"\s*:\s*"((?:[^"\\]|\\.)*)"')
_CAST_LOG = "pornoflix_cast_log"
# Przy imporcie strona hqporner bywala juz 404 i scena dostawala jej tytul (4254 scen,
# 2026-11-02). Podmieniamy go na tytul z pornoflix (decyzja Jana 2026-11-02).
_TITLE_LOG = "pornoflix_title_fix"
_BROKEN_TITLE = "oops, page not found!"
_TOLERANCE_SEC = 3
_CONCURRENCY = 4
_SPACING_SEC = 0.3
_TIMEOUT = 20.0


def _key(slug: str) -> str:
    return normalize(slug.replace("_", " ").replace("-", " "))


def _sitemap() -> dict[str, str | None]:
    """Klucz tytulu → slug pornoflix; None, gdy klucz powtarza sie w sitemapie."""
    from app.extractors._fetch import browser_get

    r = browser_get(_SITEMAP_URL, timeout=60)
    r.raise_for_status()
    out: dict[str, str | None] = {}
    for loc in re.findall(r"<loc>([^<]+)</loc>", r.text):
        slug = [x for x in loc.split("/") if x][-1]
        k = _key(slug)
        out[k] = None if k in out else slug
    return out


def _hq_key_counts() -> collections.Counter:
    with session_scope() as s:
        urls = s.execute(
            text("SELECT page_url FROM playback_sources WHERE origin = 'tube:hqpornercom'")
        ).scalars().all()
    cnt: collections.Counter = collections.Counter()
    for url in urls:
        m = _HQ_SLUG_RE.search(url or "")
        if m:
            cnt[_key(m.group(1))] += 1
    return cnt


def _candidates(since_days: int | None) -> list[tuple]:
    """Martwe zrodla hqporner w scenach bez pornoflix; najpierw sceny bez zywego zrodla."""
    since = "AND ps.dead_at > now() - make_interval(days => :days)" if since_days else ""
    with session_scope() as s:
        return s.execute(
            text(
                f"""
                SELECT ps.scene_id::text, ps.page_url, ps.duration_sec, sc.duration_sec,
                       (SELECT count(*) FROM playback_sources h
                         WHERE h.scene_id = ps.scene_id AND h.origin = 'tube:hqpornercom') AS hq_n,
                       EXISTS (SELECT 1 FROM playback_sources o
                                WHERE o.scene_id = ps.scene_id AND o.dead_at IS NULL) AS live
                  FROM playback_sources ps
                  JOIN scenes sc ON sc.id = ps.scene_id
                 WHERE ps.origin = 'tube:hqpornercom' AND ps.dead_at IS NOT NULL {since}
                   AND (ps.dead_reason LIKE 'tube-reap:%' OR ps.dead_reason LIKE 'tube page 404%')
                   AND NOT EXISTS (SELECT 1 FROM playback_sources p
                                    WHERE p.scene_id = ps.scene_id AND p.origin = :origin)
                 ORDER BY live, ps.dead_at DESC
                """
            ),
            {"origin": ORIGIN, "days": since_days or 0},
        ).all()


def _stars(page: str) -> list[str]:
    """Obsada ze strony pornoflix, w kolejnosci strony, bez powtorzen."""
    out: dict[str, str] = {}
    for slug, disp in _STAR_RE.findall(page):
        name = html_lib.unescape(_TAG_RE.sub("", disp)).strip() or slug.replace("-", " ").title()
        out.setdefault(slugify(name), name)
    return list(out.values())


def _probe(slug: str) -> tuple[str, int | None, str | None, list[str], str | None] | None:
    """(contentUrl, dlugosc, miniatura, obsada, tytul) ze strony pornoflix; None, gdy strony nie ma."""
    from app.extractors._fetch import fetch_tube_html
    from app.extractors._models import TubePageError
    from app.extractors.tubes.pornoflix import content_url

    try:
        page = fetch_tube_html(f"https://pornoflix.com/{slug}", timeout=_TIMEOUT, max_retries=1)
    except TubePageError:
        return None
    url = content_url(page)
    if not url:
        return None
    m = _DURATION_RE.search(page)
    dur = None
    if m and any(m.groups()):
        h, mi, se = (int(x or 0) for x in m.groups())
        dur = h * 3600 + mi * 60 + se
    og = _OG_IMAGE_RE.search(page)
    nm = _NAME_RE.search(page)
    name = html_lib.unescape(json.loads(f'"{nm.group(1)}"')).strip() if nm else None
    return url, dur or None, html_lib.unescape(og.group(1)) if og else None, _stars(page), name or None


def _fix_cast(s, scene_id: str, stars: list[str], scraper_id, cnt: collections.Counter) -> None:
    """Blad przy jednej scenie cofa tylko ja (savepoint), reszta paczki idzie dalej."""
    if not stars:
        cnt["cast_none"] += 1
        return
    try:
        with s.begin_nested():
            _apply_cast(s, scene_id, stars, scraper_id, cnt)
    except Exception:  # noqa: BLE001
        log.warning("pornoflix-cast: scena %s", scene_id, exc_info=True)
        cnt["cast_error"] += 1


def _apply_cast(s, scene_id: str, stars: list[str], scraper_id, cnt: collections.Counter) -> None:
    """Dopina obsade z pornoflix, a w scenie tylko z hqporner/pornoflix zdejmuje reszte od scraperow."""
    title, own_only = s.execute(
        text(
            """
            SELECT sc.title, NOT EXISTS (SELECT 1 FROM playback_sources o WHERE o.scene_id = sc.id
                                          AND o.origin NOT IN ('tube:hqpornercom', :origin))
              FROM scenes sc WHERE sc.id = CAST(:sid AS uuid)
            """
        ),
        {"sid": scene_id, "origin": ORIGIN},
    ).one()
    keep: list = []
    for pos, name in enumerate(stars):
        norm = normalize_performer(
            RawPerformer(external_id=f"hqpornercom:performer:{slugify(name)}", name=name)
        )
        performer = resolve_performer(s, norm=norm, source_id=scraper_id, context_title=title)
        keep.append(performer.id)
        added = s.execute(
            text(
                """
                INSERT INTO scene_performers (scene_id, performer_id, position, source_id)
                VALUES (CAST(:sid AS uuid), :pid, :pos, :src)
                ON CONFLICT DO NOTHING
                """
            ),
            {"sid": scene_id, "pid": performer.id, "pos": pos, "src": scraper_id},
        ).rowcount
        if added:
            cnt["cast_added"] += 1
            s.execute(
                text(f"INSERT INTO {_CAST_LOG} (scene_id, performer_id, action) VALUES (CAST(:sid AS uuid), :pid, 'add')"),
                {"sid": scene_id, "pid": performer.id},
            )
    if not own_only:
        return
    # hqporner nie podaje mezczyzn, wiec mezczyzna od scrapera przyszedl z wyszukiwania po
    # nazwisku. Zostaje tylko, gdy jego pelne nazwisko stoi w tytule; „Teddy Forest" przy
    # „the forest demands it honey" albo „Break Her In" przy „breakup" to smieci.
    others = s.execute(
        text(
            """
            SELECT sp.performer_id, p.canonical_name, p.gender::text
              FROM scene_performers sp JOIN performers p ON p.id = sp.performer_id
             WHERE sp.scene_id = CAST(:sid AS uuid) AND sp.source_id = :src
               AND NOT (sp.performer_id = ANY(:keep))
            """
        ),
        {"sid": scene_id, "src": scraper_id, "keep": keep},
    ).all()
    drop = [pid for pid, name, gender in others if not (gender == "male" and person_named_in(title, name))]
    if not drop:
        return
    removed = s.execute(
        text(
            """
            DELETE FROM scene_performers
             WHERE scene_id = CAST(:sid AS uuid) AND performer_id = ANY(:drop)
            RETURNING performer_id, position, as_alias
            """
        ),
        {"sid": scene_id, "drop": drop},
    ).all()
    for pid, pos, alias in removed:
        s.execute(
            text(
                f"INSERT INTO {_CAST_LOG} (scene_id, performer_id, action, position, as_alias) "
                "VALUES (CAST(:sid AS uuid), :pid, 'del', :pos, :alias)"
            ),
            {"sid": scene_id, "pid": pid, "pos": pos, "alias": alias},
        )
    cnt["cast_removed"] += len(removed)
    cnt["cast_scenes_pruned"] += bool(removed)


def _fix_title(s, scene_id: str, name: str | None, cnt: collections.Counter) -> None:
    """Tytul strony 404 zamienia na tytul z pornoflix; stary zostaje w logu."""
    if not name:
        return
    old = s.execute(
        text("SELECT title FROM scenes WHERE id = CAST(:sid AS uuid) AND lower(btrim(title)) = :broken"),
        {"sid": scene_id, "broken": _BROKEN_TITLE},
    ).scalar()
    if old is None:
        return
    s.execute(
        text("UPDATE scenes SET title = :t, title_normalized = :tn, slug = :slug WHERE id = CAST(:sid AS uuid)"),
        {"sid": scene_id, "t": name, "tn": normalize(name), "slug": slugify(name)},
    )
    s.execute(
        text(
            f"""
            INSERT INTO {_TITLE_LOG} (scene_id, old_title, new_title, applied_at)
            VALUES (CAST(:sid AS uuid), :old, :new, now())
            ON CONFLICT (scene_id) DO UPDATE SET new_title = EXCLUDED.new_title, applied_at = now()
            """
        ),
        {"sid": scene_id, "old": old, "new": name},
    )
    cnt["title_fixed"] += 1


def _cast_setup(s):
    s.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS {_CAST_LOG} (
                scene_id uuid NOT NULL, performer_id uuid NOT NULL, action text NOT NULL,
                position integer, as_alias text, created_at timestamptz NOT NULL DEFAULT now())
            """
        )
    )
    s.execute(
        text(
            f"""
            CREATE TABLE IF NOT EXISTS {_TITLE_LOG} (
                scene_id uuid PRIMARY KEY, old_title text NOT NULL, new_title text NOT NULL,
                applied_at timestamptz, created_at timestamptz NOT NULL DEFAULT now())
            """
        )
    )
    return s.execute(text("SELECT id FROM sources WHERE name = :n"), {"n": SCRAPER_SOURCE_NAME}).scalar_one()


def _fetch_all(slugs: list[str]) -> list[tuple[str, tuple | None | bool]]:
    """Strony pornoflix rownolegle. False = blad sieci (wroci w nastepnym przebiegu), None = strony nie ma."""

    def work(slug: str) -> tuple[str, tuple | None | bool]:
        time.sleep(_SPACING_SEC)
        try:
            return slug, _probe(slug)
        except Exception as e:  # noqa: BLE001
            log.info("pornoflix: %s: %s", slug, e)
            return slug, False

    with ThreadPoolExecutor(max_workers=_CONCURRENCY) as pool:
        return list(pool.map(work, slugs))


def run_pornoflix_rescue(
    *, since_days: int | None = 3, limit: int | None = None, dry_run: bool = False
) -> dict[str, int]:
    t0 = time.time()
    pf = _sitemap()
    hq = _hq_key_counts()
    cnt: collections.Counter = collections.Counter()
    jobs: list[tuple] = []
    taken: set[str] = set()
    for scene_id, page_url, ps_dur, sc_dur, hq_n, live in _candidates(since_days):
        cnt["candidates"] += 1
        m = _HQ_SLUG_RE.search(page_url or "")
        if not m:
            continue
        k = _key(m.group(1))
        slug = pf.get(k)
        if not slug or hq[k] != 1:
            cnt["no_match" if k not in pf else "ambiguous"] += 1
            continue
        if slug in taken:
            continue
        taken.add(slug)
        jobs.append((scene_id, slug, ps_dur, sc_dur, hq_n, live))
    if limit is not None:
        jobs = jobs[:limit]

    rows: list[dict] = []
    by_slug = {job[1]: job for job in jobs}
    for slug, res in _fetch_all(list(by_slug)):
        scene_id, _slug, ps_dur, sc_dur, hq_n, live = by_slug[slug]
        if res is False:
            cnt["error"] += 1
            continue
        if res is None:
            cnt["pf_gone"] += 1
            continue
        url, dur, thumb, stars, name = res
        if dur in TRAILER_8MIN_SEC:
            cnt["trailer_8min"] += 1
            continue
        ref = ps_dur or sc_dur
        if ref and dur and abs(ref - dur) > _TOLERANCE_SEC:
            cnt["duration_mismatch"] += 1
            continue
        rows.append({
            "scene_id": scene_id, "page_url": f"https://pornoflix.com/{slug}",
            "embed_url": url, "dur": dur, "thumb": thumb, "stars": stars, "name": name,
            "set_scene_dur": bool(dur and sc_dur is None and hq_n == 1),
        })
        cnt["attach"] += 1
        cnt["attach_dead_scene" if not live else "attach_extra"] += 1

    if not dry_run:
        for i in range(0, len(rows), 500):
            chunk = rows[i : i + 500]
            with session_scope() as s:
                scraper_id = _cast_setup(s)
                for r in chunk:
                    inserted = s.execute(
                        text(
                            """
                            INSERT INTO playback_sources
                                (scene_id, origin, page_url, embed_url, duration_sec, thumbnail_url)
                            VALUES (CAST(:scene_id AS uuid), :origin, :page_url, :embed_url, :dur, :thumb)
                            ON CONFLICT (origin, page_url) DO NOTHING
                            """
                        ),
                        {**r, "origin": ORIGIN},
                    ).rowcount
                    if r["set_scene_dur"]:
                        s.execute(
                            text(
                                "UPDATE scenes SET duration_sec = :dur "
                                "WHERE id = CAST(:scene_id AS uuid) AND duration_sec IS NULL"
                            ),
                            r,
                        )
                        cnt["scene_duration_set"] += 1
                    if inserted:
                        _fix_cast(s, r["scene_id"], r["stars"], scraper_id, cnt)
                        _fix_title(s, r["scene_id"], r["name"], cnt)
    out = dict(cnt)
    log.info("pornoflix-rescue (since_days=%s, dry_run=%s): %s w %.0f s", since_days, dry_run, out, time.time() - t0)
    return out


def run_pornoflix_cast(*, limit: int | None = None, dry_run: bool = False) -> dict[str, int]:
    """Obsada scen z dopietym juz zrodlem pornoflix (zrodla sprzed poprawki obsady)."""
    t0 = time.time()
    with session_scope() as s:
        pairs = s.execute(
            text("SELECT page_url, scene_id::text FROM playback_sources WHERE origin = :o ORDER BY created_at"),
            {"o": ORIGIN},
        ).all()
    scene_by_slug = {[x for x in url.split("/") if x][-1]: sid for url, sid in pairs}
    slugs = list(scene_by_slug)[:limit] if limit is not None else list(scene_by_slug)
    cnt: collections.Counter = collections.Counter()
    fetched = _fetch_all(slugs)
    for i in range(0, len(fetched), 500):
        with session_scope() as s:
            scraper_id = _cast_setup(s)
            for slug, res in fetched[i : i + 500]:
                if not res:
                    cnt["error" if res is False else "pf_gone"] += 1
                    continue
                _fix_cast(s, scene_by_slug[slug], res[3], scraper_id, cnt)
                _fix_title(s, scene_by_slug[slug], res[4], cnt)
            if dry_run:
                s.rollback()
    out = dict(cnt)
    log.info("pornoflix-cast (dry_run=%s): %s w %.0f s", dry_run, out, time.time() - t0)
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--all", action="store_true", help="wszystkie martwe, nie tylko swieze")
    p.add_argument("--cast", action="store_true", help="tylko obsada scen z dopietym pornoflix")
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--limit", type=int, help="najwyzej tyle stron pornoflix (proba)")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.cast:
        print(run_pornoflix_cast(limit=a.limit, dry_run=a.dry_run), flush=True)
    else:
        print(run_pornoflix_rescue(since_days=None if a.all else a.days, limit=a.limit, dry_run=a.dry_run), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
