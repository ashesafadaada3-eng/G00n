"""Zadania workera (APScheduler, in-process). Interwaly i rozmiary porcji sa w Settings
(`app/config.py`, env `GOON_SCHED_*`); 0 wylacza zadanie.

APScheduler in-process wystarcza dla jednego workera; dla kilku trzeba by wspolnego
job store i blokady.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone
from typing import Any

from apscheduler.executors.pool import ThreadPoolExecutor as APThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import Settings
from app.connectors import get_movie_connectors
from app.connectors.stashdb import StashDBConnector
from app.connectors.tpdb import TPDBConnector
from app.ingest import ingest_from_connector, ingest_movies_from_connector
from app.scheduler.browse_latest import run_browse_latest
from app.scheduler.performer_driven import run_continuous_one_at_a_time, run_performer_driven

log = logging.getLogger(__name__)


# Kotwica siatki uruchomien. Bez start_date kazdy restart workera odsuwal nastepne
# uruchomienie o pelny interwal i dzienny movie-ingest nie odpalal po 15 restartach w 3 dni
# (zgloszenia 93d3c485, 2fbf1c73). 05:00 UTC = maly ruch, poza godzinami recznych deployow.
INTERVAL_ANCHOR = datetime(2026, 1, 1, 5, 0, tzinfo=timezone.utc)

# Twardy limit dla zadan z zewnetrznym HTTP. Zawieszony connector blokowal zadanie godzinami,
# a max_instances=1 kolejne uruchomienia (2026-06-02: 6 przebiegow wisialo 8,7 h). Po
# limicie slot sie zwalnia, osierocony watek dozywa do restartu, a wiersz 'running'
# sprzata _job_reap_stuck.
_JOB_TIMEOUT_SEC = 1800

# StashDB nie wisi, tylko mieli: API oddaje strone 100 scen w ~1 s, a zapis nowej sceny
# trwa 2-5 s, wiec porcja 500+ scen z 6 h przekracza 30 min (GOON-A0: 8, 10, 11, 12, 13
# i 30.11.2026, wszystkie przebiegi skonczyly sie sukcesem, najdluzszy 75 min). Limit pod
# reaperem ingest_runs (2 h), zeby alarm dalej lapal prawdziwe zawieszenie.
_STASHDB_TIMEOUT_SEC = 7200

# Watki harmonogramu. Kazdy zajety watek trzyma zwykle jedno polaczenie z bazy, wiec pula
# workera (DB_POOL_SIZE + DB_MAX_OVERFLOW w docker-compose) musi byc wieksza, z zapasem na
# watki po limicie czasu i wewnetrzne pule zadan. Przy 5 + 10 o 05:00 UTC zabraklo
# polaczen dla importu filmow (GOON-CA 27.11.2026); test pilnuje tej rownowagi.
SCHEDULER_THREADS = 20

# Watki po limicie czasu dalej pracuja (Pythona nie da sie przerwac). Bez tej listy kolejne
# uruchomienie, albo nastepny etap dedupu, startowalo obok nich i dwa scalania ruszaly te
# same sceny; kaskada przy skasowaniu sceny zabierala wtedy zrodla (przeglad kodu
# 2.11.2026). Klucz to grupa (domyslnie etykieta), zadania scalajace dziela grupe MERGE.
_ORPHANS: dict[str, Future] = {}
_ORPHANS_LOCK = threading.Lock()
MERGE = "merge"


def _run(
    fn: Callable[[], Any],
    *,
    label: str,
    timeout_sec: int | None = _JOB_TIMEOUT_SEC,
    quiet: bool = False,
    group: str | None = None,
) -> Any:
    """Uruchamia zadanie, loguje wyjatek zamiast go rzucac i zwraca wynik (None przy bledzie).

    `timeout_sec=None` uruchamia w biezacym watku. `quiet` pomija logi start/koniec dla
    zadan odpalanych co kilka minut, ktore same loguja, gdy cos zrobia. Gdy watek z tej
    samej grupy (`group`, domyslnie etykieta) przekroczyl limit i dalej pracuje, zadanie
    jest pomijane.
    """
    key = group or label
    with _ORPHANS_LOCK:
        prev = _ORPHANS.get(key)
        if prev is not None and not prev.done():
            log.error("[scheduler] %s pominiete: watek grupy %s po limicie dalej pracuje", label, key)
            return None
        _ORPHANS.pop(key, None)
    if not quiet:
        log.info("[scheduler] %s starting", label)
    ex = ThreadPoolExecutor(max_workers=1) if timeout_sec else None
    fut: Future | None = None
    try:
        if ex:
            fut = ex.submit(fn)
            out = fut.result(timeout=timeout_sec)
        else:
            out = fn()
    except FutureTimeout:
        log.error("[scheduler] %s HUNG > %ds, zwalniam slot", label, timeout_sec)
        if fut is not None:
            with _ORPHANS_LOCK:
                _ORPHANS[key] = fut
        return None
    except Exception:
        log.exception("[scheduler] %s failed", label)
        return None
    finally:
        if ex:
            ex.shutdown(wait=False)
    if not quiet:
        log.info("[scheduler] %s done%s", label, "" if out is None else f": {out}")
    return out


def _job_tpdb() -> None:
    _run(lambda: ingest_from_connector(TPDBConnector(), use_delta=True), label="tpdb")


def _job_stashdb() -> None:
    _run(
        lambda: ingest_from_connector(StashDBConnector(), use_delta=True),
        label="stashdb",
        timeout_sec=_STASHDB_TIMEOUT_SEC,
    )


def _job_performer_driven(top_n: int) -> None:
    _run(lambda: run_performer_driven(top_n=top_n, per_performer_limit=50), label="performer-driven")


def _job_performer_continuous(refresh_after_days: int) -> None:
    """Jeden performer na tick, po wszystkich tubach. Tick trwa 50-80 s, a max_instances=1
    i coalesce sprawiaja, ze realne tempo to okolo jeden performer na minute."""
    _run(
        lambda: run_continuous_one_at_a_time(
            refresh_after_days=refresh_after_days, per_performer_limit=None
        ),
        label="performer-continuous",
        timeout_sec=None,
        quiet=True,
    )


def _job_reap_stuck() -> None:
    """Czysci ingest_runs wiszace w 'running' ponad 2 h; reaper przy starcie nie lapie
    zawisow, gdy worker dlugo zyje (2026-06-02: 8,7 h)."""
    from app.scheduler.worker import reap_stuck_ingest_runs  # cykl importow z worker.py

    reaped = _run(reap_stuck_ingest_runs, label="reap-stuck", timeout_sec=None, quiet=True)
    if reaped:
        log.warning("[scheduler] periodic reaper: %d stuck ingest_runs", reaped)


def _job_deep_crawl(pages_per_run: int) -> None:
    """Pelne katalogi browse-tubow, round-robin, wznawialny kursor (deep_crawl.py)."""
    from app.scheduler.deep_crawl import run_deep_crawl

    _run(lambda: run_deep_crawl(pages_per_run=pages_per_run), label="deep-crawl", timeout_sec=3600)


def _job_browse_latest(max_pages: int) -> None:
    _run(lambda: run_browse_latest(max_pages=max_pages), label="browse-latest", timeout_sec=None)


_MOVIE_INGEST_TIMEOUT_SEC = 360
# pandamovies odpowiada po ok. 30 s na zapytanie i konczyl tuz po 6 min (GOON-1V, 10.2026).
_MOVIE_INGEST_TIMEOUT_OVERRIDE_SEC = {"pandamovies": 900}


def _job_movie_ingest() -> None:
    """Filmy: paradisehill najpierw (rekord kanoniczny), potem mirrory dooplay, ktore
    doklejaja do niego zrodla. Kazdy connector z osobnym limitem 6 min: sam try/except nie
    chroni przed zawieszeniem i jeden mirror blokowal reszte (2026-05-30). Zdrowy przebieg
    to ok. 50 s."""
    for name, cls in get_movie_connectors():
        _run(
            lambda cls=cls: ingest_movies_from_connector(cls(), use_delta=True),
            label=f"movie-ingest {name}",
            timeout_sec=_MOVIE_INGEST_TIMEOUT_OVERRIDE_SEC.get(name, _MOVIE_INGEST_TIMEOUT_SEC),
        )


def _job_comics_ingest() -> None:
    """Komiksy: najnowsze z allporncomic, novelcrow i multporn (app/comics/ingest.py)."""
    from app.comics.ingest import ingest_latest

    _run(lambda: ingest_latest(max_pages=3), label="comics-ingest", timeout_sec=30 * 60)


def _job_minor_scenes() -> None:
    """Sceny z tagami lolicon/shotacon itp. (app/scheduler/minor_scenes.py, 27.11.2026)."""
    from app.db import session_scope
    from app.scheduler.minor_scenes import hide_minor_scenes

    def run() -> int:
        with session_scope() as session:
            n = hide_minor_scenes(session)
        if n:
            log.info("minor-scenes: schowane zrodla=%d", n)
        return n

    _run(run, label="minor-scenes", timeout_sec=5 * 60, quiet=True)


def _job_refresh_taxonomy_counts() -> None:
    """Denormalizowane scene_count na tagach, performerach i studiach (migracja 0019)."""
    from app.scheduler.taxonomy_counts import refresh_taxonomy_counts

    _run(refresh_taxonomy_counts, label="taxonomy-counts", timeout_sec=None)


def _job_content_filter_scenes(full: bool) -> None:
    """Sceny chowane filtrem tresci (migracja 0067, GOON-D6): nowe albo wszystkie."""
    from app.content_filters import refresh_scene_table
    from app.db import session_scope

    def run() -> int:
        with session_scope() as session:
            return refresh_scene_table(session, full=full)

    _run(
        run, label="content-filter-scenes" + (" full" if full else ""),
        timeout_sec=None, quiet=not full,
    )


def _job_site_icons() -> None:
    """Loga stron do zakladki Sites; pliki mlodsze niz 14 dni zostaja."""
    from scripts.site_icons import live_sitetags, refresh_site_icons

    _run(lambda: refresh_site_icons(live_sitetags()), label="site-icons", timeout_sec=None)


def _job_phash_backfill(batch: int) -> None:
    from app.scheduler.phash_backfill import run_phash_backfill

    out = _run(lambda: run_phash_backfill(batch=batch), label="phash-backfill", quiet=True)
    if out and out.get("taken"):
        log.info("[scheduler] phash backfill %s", out)


def _job_duration_plan() -> None:
    """Kolejka scen bez dlugosci (bez niej scena wypada z feedu); ON CONFLICT DO NOTHING."""
    from app.scheduler.duration_backfill import plan_duration_backfill

    _run(plan_duration_backfill, label="duration-plan", quiet=True)


def _job_duration_backfill(batch: int) -> None:
    from app.scheduler.duration_backfill import run_duration_backfill

    out = _run(lambda: run_duration_backfill(batch=batch), label="duration-backfill", quiet=True)
    if out and out.get("taken"):
        log.info("[scheduler] duration backfill %s", out)


def _job_phash_blacklist() -> None:
    """Phashe zaslepek i czarnych klatek dzielone przez setki scen (audyt 2026-07-27)."""
    from app.scheduler.phash_blacklist import run_phash_blacklist

    _run(run_phash_blacklist, label="phash-blacklist")


def _job_tag_tail_trim() -> None:
    """Ogon tagow rule34video (booru: postacie, serie, autorzy)."""
    from app.scheduler.tag_tail_trim import run

    _run(run, label="tag-tail-trim", timeout_sec=None)


def _job_junk_performers() -> None:
    """Kategorie i studia udajace performerow ("Creampie", "Brazzers")."""
    from app.scheduler.junk_performers import run_junk_performer_cleanup

    _run(run_junk_performer_cleanup, label="junk-performers", group=MERGE)


def _job_dedup(plan_phash: bool) -> None:
    """Duplikaty, ktore przepuscil resolver: cztery strategie po kolei, od najtanszych.
    Jako osobne zadania startowaly razem o 05:00 i 17:00 i rownolegle scalaly te same sceny.

    - title-duration: ten sam performer, identyczny tytul i dlugosc. Limit godzina, bo
      przebieg po serii restartow scalil 67 tys. scen w 90 min (GOON-V).
    - studio-title: to samo studio i rdzen tytulu, kopie z tubow pisza tytul po swojemu.
    - thumb-asset: hdporn.gg i fullmovies.xxx, ten sam film pod roznymi tytulami,
      rozpoznany po asset-id miniatury; odrasta przy re-ingescie.
    - phash: ta sama miniatura, wspolna osoba, ta sama dlugosc; phash dochodzi po ingescie,
      wiec resolver takich kopii nie widzial (zgloszenie 49d7fc85, 5.11.2026).
    - skroty: kilkuminutowy skrot studia pod tym samym tytulem idzie do pelnej sceny.
    - bulk-dedup: siatka bezpieczenstwa po wspolnych performerach. cross_source_only, bo
      pelne pary na plodnego performera zjadaly 6 GB (2026-06-06); ok. 60 tys. par i
      31-37 min na przebieg (GOON-A0).

    Na koniec kolejka phash: sceny bez phasha, ktore maja z czym sie skleic. Bez planowania
    kolejka raz oprozniona juz nie rosla (2026-10-25: phash mialo 20-25% nowych scen,
    kandydatow 534 tys.). Po scalaniu, nie obok: osobne zadanie startowalo razem z dedupem
    i wstawialo do kolejki sceny, ktore ten wlasnie skasowal (GOON-A9). Plan ok. 5 min.
    """
    from app.scheduler.bulk_dedup import run_bulk_dedup
    from app.scheduler.phash_backfill import plan_phash_backfill
    from app.scheduler.phash_dedup import run_phash_dedup
    from app.scheduler.trailer_twins import run_trailer_twins
    from app.scheduler.studio_title_dedup import run_studio_title_dedup
    from app.scheduler.thumb_dedup import run_thumb_asset_dedup
    from app.scheduler.title_duration_dedup import run_title_duration_dedup

    _run(
        lambda: run_title_duration_dedup(playback_only=True, commit=True),
        label="title-duration-dedup",
        group=MERGE,
        timeout_sec=3600,
    )
    _run(
        lambda: run_studio_title_dedup(days=30, commit=True), label="studio-title-dedup", group=MERGE
    )
    _run(lambda: run_thumb_asset_dedup(commit=True), label="thumb-asset-dedup", group=MERGE)
    _run(lambda: run_phash_dedup(days=21), label="phash-dedup", group=MERGE, timeout_sec=3600)
    _run(lambda: run_trailer_twins(days=21), label="trailer-twins", group=MERGE, timeout_sec=1800)
    _run(
        lambda: run_bulk_dedup(strategy="performers", dry_run=False, cross_source_only=True),
        label="bulk-dedup-performers",
        group=MERGE,
        timeout_sec=3600,
    )
    if plan_phash:
        _run(plan_phash_backfill, label="phash-plan", quiet=True, group=MERGE)


def _job_dead_reap(per_origin: int) -> None:
    """Martwe zrodla sxyprn i eporner (strona mowi, ze film usuniety); ok. 20 min."""
    from app.scheduler.dead_reap import run_dead_reap

    _run(lambda: run_dead_reap(per_origin=per_origin), label="dead-reap", timeout_sec=3600)


def _job_pornoflix_rescue() -> None:
    """Martwe w ostatnich dniach zrodla hqporner dostaja odpowiednik z pornoflix."""
    from app.scheduler.pornoflix_rescue import run_pornoflix_rescue

    _run(lambda: run_pornoflix_rescue(since_days=3), label="pornoflix-rescue", timeout_sec=3600)


def _job_hoster_dns() -> None:
    """Zrodla filmow u hosterow bez domeny w DNS (lulu) chowane; wracaja same."""
    from app.scheduler.hoster_dns import run_hoster_dns_watch

    out = _run(run_hoster_dns_watch, label="hoster-dns", quiet=True)
    if out and (out["marked"] or out["revived"]):
        log.info("[scheduler] hoster-dns %s", out)


def _job_paradisehill_cdn() -> None:
    """Zrodla filmow paradisehill chowane, gdy ich serwer wideo lezy; wracaja same."""
    from app.scheduler.paradisehill_cdn import run_paradisehill_cdn_watch

    out = _run(run_paradisehill_cdn_watch, label="paradisehill-cdn", quiet=True)
    if out and (out["marked"] or out["revived"]):
        log.info("[scheduler] paradisehill-cdn %s", out)


def _job_ingest_watchdog(max_age_hours: int, search_max_age_hours: int, movie_max_age_hours: int) -> None:
    """Swiezosc per origin (sceny i filmy) oraz jakosc listingu, parsera i odtwarzania.
    Osobne wywolania, zeby awaria jednego sprawdzenia nie zdjela drugiego."""
    from app.scheduler.ingest_watchdog import run_ingest_freshness_watchdog
    from app.scheduler.quality_watchdog import run_quality_watchdogs

    res = _run(
        lambda: run_ingest_freshness_watchdog(
            max_age_hours=max_age_hours,
            search_max_age_hours=search_max_age_hours,
            movie_max_age_hours=movie_max_age_hours,
        ),
        label="ingest-watchdog",
        timeout_sec=None,
        quiet=True,
    )
    if res and res["stale"]:
        log.warning("[scheduler] ingest-watchdog: %d stale origin(s)", len(res["stale"]))
    q = _run(run_quality_watchdogs, label="quality-watchdog", timeout_sec=None, quiet=True)
    if q:
        log.info("[scheduler] quality-watchdog: %s", q["summary"])


def _job_hetzner_monitor() -> None:
    """Transfer z Hetznera, alert do Sentry przy progach; bez HETZNER_API_TOKEN no-op."""
    from app.scheduler.hetzner_monitor import run_hetzner_bandwidth_check

    _run(run_hetzner_bandwidth_check, label="hetzner-monitor", timeout_sec=None, quiet=True)


def _job_source_stats() -> None:
    """Ranking zrodel w zakladce Sites (swiezosc, bogactwo, zdrowie z telemetrii)."""
    from app.scheduler.source_stats import run_source_stats

    _run(run_source_stats, label="source-stats")


def _job_retention() -> None:
    """Kasuje stare wiersze z tabel, ktore rosna bez konca (scheduler/retention.py)."""
    from app.scheduler.retention import run_retention

    _run(run_retention, label="retention")


def _job_tpdb_movie_enrich(batch: int) -> None:
    """Obsada, kategorie, studio i UUID z TPDB /movies dla filmow bez obsady lub studia."""
    from app.db import session_scope
    from app.enrich.tpdb_movies import run_tpdb_movie_enrich

    _run(lambda: run_tpdb_movie_enrich(session_scope, limit=batch), label="tpdb-movie-enrich")


def _job_clips_latest(pages: int) -> None:
    from app.scheduler.clips_ingest import run_redgifs_latest

    _run(lambda: run_redgifs_latest(pages=pages), label="clips-latest")


def _job_clips_reap(batch: int) -> None:
    """HEAD na plikach najdawniej sprawdzanych klipow, 403/404/410 = martwy."""
    from app.scheduler.clips_ingest import reap_dead

    _run(lambda: reap_dead(limit=batch, apply=True, sleep=0.1), label="clips-reap")


def _job_clips_maintenance() -> None:
    """Decay afinicznosci i retencja zdarzen feedu Edge."""
    from app.scheduler.clips_ingest import run_clips_maintenance

    _run(run_clips_maintenance, label="clips-maintenance")


def _every(
    sched: BlockingScheduler,
    fn: Callable[..., None],
    job_id: str,
    *,
    hours: int = 0,
    minutes: int = 0,
    seconds: int = 0,
    args: tuple = (),
    anchored: bool = True,
) -> None:
    """Rejestruje zadanie co podany interwal; interwal 0 = zadanie wylaczone."""
    if not (hours or minutes or seconds):
        return
    sched.add_job(
        fn,
        IntervalTrigger(
            hours=hours, minutes=minutes, seconds=seconds,
            start_date=INTERVAL_ANCHOR if anchored else None,
        ),
        args=list(args),
        id=job_id,
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    log.info("scheduler: %s every %dh%dm%ds %s", job_id, hours, minutes, seconds, args or "")


def build_scheduler(s: Settings) -> BlockingScheduler:
    # misfire_grace_time domyslnie 1 s: o 05:00 startuje kilkanascie zadan naraz i dzienny
    # movie-ingest dostawal watek sekunde po czasie, wiec APScheduler go pomijal, dzien w
    # dzien (2026-09-19). Godzina zapasu; coalesce i tak zbija zaleglosci w jedno uruchomienie.
    # Pula 20 zamiast domyslnych 10: ok. 28 zadan dzieli kotwice, a dedup trzyma watek do
    # 3 h, wiec reszta czekala w kolejce dluzej niz godzina zapasu i przepadala (przeglad 2.11).
    sched = BlockingScheduler(
        timezone="UTC",
        job_defaults={"misfire_grace_time": 3600},
        executors={"default": APThreadPoolExecutor(max_workers=SCHEDULER_THREADS)},
    )

    def every(fn: Callable[..., None], job_id: str, **kw: Any) -> None:
        _every(sched, fn, job_id, **kw)

    every(_job_site_icons, "site-icons", hours=24)
    every(_job_tpdb, "tpdb", hours=s.sched_tpdb_hours)
    every(_job_stashdb, "stashdb", hours=s.sched_stashdb_hours)
    every(
        _job_performer_driven, "performer_driven",
        hours=s.sched_performer_driven_hours, args=(s.sched_performer_driven_top_n or 20,),
    )
    every(
        _job_browse_latest, "browse_latest",
        hours=s.sched_browse_latest_hours, args=(s.sched_browse_latest_max_pages or 5,),
    )
    every(_job_clips_latest, "clips_latest", hours=s.sched_clips_hours, args=(s.clips_latest_pages or 5,))
    every(_job_clips_maintenance, "clips_maintenance", hours=s.sched_clips_maintenance_hours)
    every(_job_clips_reap, "clips_reap", hours=s.sched_clips_reap_hours, args=(s.clips_reap_batch or 1000,))
    every(_job_dedup, "dedup", hours=s.sched_dedup_hours, args=(bool(s.sched_phash_backfill_minutes),))
    every(
        _job_tpdb_movie_enrich, "tpdb_movie_enrich",
        hours=s.sched_tpdb_movie_enrich_hours, args=(s.tpdb_movie_enrich_batch or 200,),
    )
    every(_job_phash_blacklist, "phash_blacklist", hours=s.sched_phash_blacklist_hours)
    if s.sched_duration_backfill_minutes:
        # Plan co 30 min, nie raz na dobe: xnxx/xhamster/xvideos nie daja dlugosci przy
        # ingescie i swieze sceny byly ukryte do 24 h (2026-10-20). Plan trwa ok. 5 s.
        every(_job_duration_plan, "duration_plan", minutes=30)
    every(
        _job_duration_backfill, "duration_backfill",
        minutes=s.sched_duration_backfill_minutes, args=(s.sched_duration_backfill_batch or 300,),
    )
    every(
        _job_phash_backfill, "phash_backfill",
        minutes=s.sched_phash_backfill_minutes, args=(s.sched_phash_backfill_batch or 400,),
    )
    every(_job_tag_tail_trim, "tag_tail_trim", hours=s.sched_tag_tail_trim_hours)
    every(_job_junk_performers, "junk_performers", hours=s.sched_junk_performers_hours)
    every(_job_dead_reap, "dead_reap", hours=s.sched_dead_reap_hours, args=(s.dead_reap_per_origin or 1500,))
    every(_job_paradisehill_cdn, "paradisehill_cdn", minutes=30)
    every(_job_hoster_dns, "hoster_dns", hours=6)
    every(_job_pornoflix_rescue, "pornoflix_rescue", hours=24)
    every(
        _job_ingest_watchdog, "ingest_watchdog",
        hours=s.sched_ingest_watchdog_hours,
        args=(
            s.ingest_watchdog_max_age_hours or 48,
            s.ingest_watchdog_search_max_age_hours or 168,
            s.ingest_watchdog_movie_max_age_hours or 72,
        ),
    )
    every(_job_hetzner_monitor, "hetzner_monitor", hours=s.sched_hetzner_monitor_hours)
    every(_job_source_stats, "source_stats", hours=s.sched_source_stats_hours)
    every(_job_retention, "retention", hours=24)
    every(_job_movie_ingest, "movie_ingest", hours=s.sched_movie_ingest_hours)
    every(_job_comics_ingest, "comics_ingest", hours=6)
    every(_job_minor_scenes, "minor_scenes", hours=1)
    every(_job_refresh_taxonomy_counts, "taxonomy_counts", hours=s.sched_taxonomy_counts_hours)
    if s.sched_content_filter_scenes_minutes:
        every(
            _job_content_filter_scenes, "content_filter_scenes",
            minutes=s.sched_content_filter_scenes_minutes, args=(False,), anchored=False,
        )
        every(_job_content_filter_scenes, "content_filter_scenes_full", hours=1, args=(True,))
    every(
        _job_performer_continuous, "performer_continuous",
        seconds=s.sched_performer_continuous_seconds,
        args=(s.sched_performer_continuous_refresh_days or 30,),
        anchored=False,
    )
    every(_job_deep_crawl, "deep_crawl", hours=s.sched_deep_crawl_hours, args=(s.deep_crawl_pages_per_run or 60,))
    every(_job_reap_stuck, "reap_stuck", hours=1)
    return sched
