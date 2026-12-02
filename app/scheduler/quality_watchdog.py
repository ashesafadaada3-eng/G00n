"""Watchdogi jakosci zrodel, uzupelnienie freshness z ingest_watchdog.py.

Freshness widzi tylko "brak nowych pozycji". Cztery klasy awarii, ktore przez to przechodzily
(wszystkie z 10.2026): watchporn zmienil motyw i parser dopinal 12 performerow na scene
z kart "related" (ingest "zdrowy", new>0); galaxyporn, latestpornvideo i porndish oddaja
sceny bez dlugosci (apka filtruje min 60 s, wiec sa niewidoczne, a licznik new rosnie);
porndoe oddawal 31 tych samych scen (listing pelny, new=0, nie wiadomo czy to serwis stoi,
czy czytamy zla strone); perverzija grala w 50% przy "zywych" zrodlach.

Trzy sprawdzenia, kazde z wlasnym fingerprintem w Sentry (jedno issue na zrodlo i rodzaj,
bez spamu co 6 h):

- **listing** (ingest_runs z label browse-latest:<sitetag>): ostatnie przebiegi scrapera z seen=0 albo wyjatkiem = listing
  pusty lub blad; dlugi ciag seen>0 i new=0 u zrodla publikujacego codziennie = czytamy
  zla strone (rotacja karuzeli, endpoint nie sortowany po dacie).
- **parser** (playback_sources + scenes z 24 h wobec 14 dni wczesniej): skok lub zanik
  performerow na scene, udzial scen bez dlugosci, bez miniatury. Lapie zmiane motywu
  strony w pierwszej dobie, bez czekania na zgloszenie z apki.
- **playback** (playback_events 24 h wobec 7 dni): spadek udanych odtworzen per origin,
  plus serwis z >= 300 zywymi zrodlami i zerem udanych odtworzen w 7 dni (cicha awaria).

`to_sentry=False` daje sam odczyt (reczne sprawdzenie bez zasmiecania issue).
"""
from __future__ import annotations

import logging
import statistics
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.db import session_scope

log = logging.getLogger(__name__)

# listing
_LISTING_EMPTY_STREAK = 3        # tyle ostatnich przebiegow z seen=0/bledem z rzedu
_LISTING_ALLKNOWN_STREAK = 8     # tyle przebiegow (48 h przy co 6 h) z seen>0 i new=0
_LISTING_ALLKNOWN_MAX_GAP_DAYS = 2.0  # tylko zrodla publikujace co najmniej co 2 dni
# parser
_PARSER_MIN_RECENT = 10
_PARSER_MIN_BASE = 30
# playback
_PLAYBACK_MIN_ATTEMPTS = 30
_PLAYBACK_MIN_BASE_ATTEMPTS = 50
_SILENT_MIN_LIVE = 300
_WV_SHIFT_MIN_ATTEMPTS = 30
_WV_SHIFT_MIN_BASE = 60
_WV_SHIFT_BASE_NATIVE = 0.7
_WV_SHIFT_NOW_NATIVE = 0.3
# Rodzaje bledow, ktore apka zaczela wysylac 22.11.2026 (OTA z telemetria cichych awarii).
# Dotad te same awarie nie zostawialy wiersza, wiec okno bazowe (7 dni wstecz) ich nie zna i
# spadek skutecznosci po wydaniu bylby sztuczny. Do _NEW_KINDS_UNTIL pomijamy je w porownaniu.
_NEW_KINDS = ["webview_no_url", "webview_net", "no_links", "resolve_client", "stall"]
_NEW_KINDS_UNTIL = datetime(2026, 12, 1, tzinfo=UTC)


def _cadence_gap_days(session, origin: str, lookback_days: int = 60) -> float | None:
    """Mediana odstepu (w dobach) miedzy dniami, w ktorych zrodlo dalo nowe pozycje."""
    rows = session.execute(
        text(
            "SELECT DISTINCT created_at::date AS d FROM playback_sources "
            "WHERE origin = :o AND created_at > now() - make_interval(days => :lb) ORDER BY d"
        ),
        {"o": origin, "lb": lookback_days},
    ).all()
    days = [r[0] for r in rows]
    if len(days) < 5:
        return None
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    return float(statistics.median(gaps)) if gaps else None


def _listing_empty(run) -> bool:
    """Przebieg bez pozycji albo z bledem. Nie liczy sie przebieg, w ktorym scraper pominal
    celowo wszystko, co bylo na stronie (yesporn: RSS z samymi 8-minutowymi wycinkami, GOON-8Q,
    3.11.2026); pusta strona albo blad pobran dalej koncza sie seen=0 bez `skipped` lub failed."""
    return run.failed or (run.seen == 0 and not run.skipped)


def check_listing_health(session) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            "SELECT substr(label, 15) AS sitetag, started_at, records_seen AS seen, "
            "records_new AS new, status = 'failed' AS failed, errors->>'message' AS note, "
            "coalesce((errors->>'skipped')::int, 0) AS skipped "
            "FROM ingest_runs WHERE started_at > now() - interval '60 hours' "
            "AND label LIKE 'browse-latest:%' ORDER BY 1, started_at DESC"
        )
    ).all()
    by_tag: dict[str, list] = defaultdict(list)
    for r in rows:
        by_tag[r.sitetag].append(r)
    from app.scheduler.ingest_watchdog import (  # noqa: PLC0415
        _BROWSE_MAX_AGE_OVERRIDE_H,
        _FROZEN_BROWSE,
        _cadence_threshold_h,
    )

    out: list[dict[str, Any]] = []
    for sitetag, runs in by_tag.items():
        if sitetag in _FROZEN_BROWSE:
            continue
        last = runs[:_LISTING_EMPTY_STREAK]
        if len(last) >= _LISTING_EMPTY_STREAK and all(_listing_empty(r) for r in last):
            note = next((r.note for r in last if r.note), None)
            out.append(
                {
                    "sitetag": sitetag,
                    "problem": "empty",
                    "runs": len(last),
                    "note": note,
                    "level": "warning",
                    "message": (
                        f"listing-watchdog: {sitetag} listing pusty albo blad w {len(last)} "
                        f"przebiegach z rzedu" + (f" ({note[:120]})" if note else "")
                    ),
                }
            )
            continue
        last = runs[:_LISTING_ALLKNOWN_STREAK]
        if len(last) >= _LISTING_ALLKNOWN_STREAK and all(
            (not r.failed) and r.seen > 0 and r.new == 0 for r in last
        ):
            gap = _cadence_gap_days(session, f"tube:{sitetag}")
            # 8 przebiegow to 48 h, a serwisy hentai wydaja raz na 1-3 dni: nowe pozycje
            # dalej przychodzily, a alarm wisial (2026-10-20, hentaigasm/hentaiplay/hentaimama).
            # Alarm dopiero, gdy cisza w zrodle przekroczy prog z jego kadencji.
            origin = f"tube:{sitetag}"
            newest = session.execute(
                text("SELECT max(created_at) FROM playback_sources WHERE origin = :o"),
                {"o": origin},
            ).scalar()
            silence_h = (
                (datetime.now(UTC) - newest).total_seconds() / 3600.0 if newest is not None else None
            )
            quiet_enough = silence_h is None or silence_h >= _cadence_threshold_h(
                session,
                origin=origin,
                table="playback_sources",
                base_h=_BROWSE_MAX_AGE_OVERRIDE_H.get(sitetag, 48),
            )
            if quiet_enough and gap is not None and gap <= _LISTING_ALLKNOWN_MAX_GAP_DAYS:
                seen = sum(r.seen for r in last)
                out.append(
                    {
                        "sitetag": sitetag,
                        "problem": "all_known",
                        "runs": len(last),
                        "seen": seen,
                        "gap_days": gap,
                        "level": "warning",
                        "message": (
                            f"listing-watchdog: {sitetag} {len(last)} przebiegi z rzedu, {seen} pozycji "
                            f"i 0 nowych, a zrodlo publikuje co {gap:.0f} d: zla strona listingu "
                            f"(rotacja, brak sortu po dacie) albo serwis stanal"
                        ),
                    }
                )
    return out


def check_parser_quality(session) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            WITH w AS (
              SELECT ps.origin, ps.scene_id, ps.thumbnail_url,
                     (ps.created_at > now() - interval '24 hours') AS recent
              FROM playback_sources ps
              WHERE ps.origin LIKE 'tube:%' AND ps.created_at > now() - interval '15 days'
            )
            SELECT w.origin, w.recent, count(*) AS n,
                   avg((SELECT count(*) FROM scene_performers sp WHERE sp.scene_id = w.scene_id)) AS perf,
                   -- Scena czekajaca w kolejce dlugosci to nie blad parsera (xnxx/xhamster/
                   -- xvideos nigdy nie daja dlugosci przy ingescie, dolicza ja backfill).
                   -- Wiersz zamkniety bez wyniku liczy sie dalej, wiec padniety backfill
                   -- (np. martwe proxy perverzija 2026-10-19) nadal alarmuje.
                   avg(CASE WHEN x.duration_sec IS NULL AND NOT EXISTS (
                         SELECT 1 FROM duration_backfill_queue q
                         WHERE q.scene_id = x.id AND q.done_at IS NULL
                       ) THEN 1.0 ELSE 0.0 END) AS dur_null,
                   avg(CASE WHEN w.thumbnail_url IS NULL THEN 1.0 ELSE 0.0 END) AS thumb_null
            FROM w JOIN scenes x ON x.id = w.scene_id
            GROUP BY 1, 2
            """
        )
    ).all()
    stats: dict[str, dict[bool, Any]] = defaultdict(dict)
    for r in rows:
        stats[r.origin][bool(r.recent)] = r
    out: list[dict[str, Any]] = []
    for origin, parts in stats.items():
        rec, base = parts.get(True), parts.get(False)
        if rec is None or base is None or rec.n < _PARSER_MIN_RECENT or base.n < _PARSER_MIN_BASE:
            continue
        pr, pb = float(rec.perf or 0), float(base.perf or 0)
        dr, db = float(rec.dur_null or 0), float(base.dur_null or 0)
        tr, tb = float(rec.thumb_null or 0), float(base.thumb_null or 0)
        probs: list[tuple[str, str]] = []
        if pb >= 0 and pr >= 2.5 * max(pb, 0.4) and pr - pb >= 3:
            probs.append(("perf_inflated", f"obsada rozdeta: {pr:.1f} performerow na scene (wczesniej {pb:.1f}), karty related?"))
        if pb >= 0.8 and pr <= 0.25 * pb:
            probs.append(("perf_lost", f"obsada zniknela: {pr:.2f} na scene (wczesniej {pb:.2f})"))
        if dr >= 0.5 and db <= 0.25:
            probs.append(("duration_lost", f"{dr*100:.0f}% scen bez dlugosci (wczesniej {db*100:.0f}%), apka je ukrywa"))
        if tr >= 0.5 and tb <= 0.25:
            probs.append(("thumb_lost", f"{tr*100:.0f}% zrodel bez miniatury (wczesniej {tb*100:.0f}%)"))
        for metric, desc in probs:
            out.append(
                {
                    "origin": origin,
                    "metric": metric,
                    "recent_n": int(rec.n),
                    "base_n": int(base.n),
                    "level": "warning",
                    "message": f"parser-watchdog: {origin} {desc} (24 h: {int(rec.n)} scen, baza {int(base.n)})",
                }
            )
    return out


def check_playback_health(session) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            SELECT origin,
                   count(*) FILTER (WHERE created_at > now() - interval '24 hours') AS att24,
                   avg(CASE WHEN status = 'success' THEN 1.0 ELSE 0.0 END)
                       FILTER (WHERE created_at > now() - interval '24 hours') AS ok24,
                   count(*) FILTER (WHERE created_at <= now() - interval '24 hours') AS attb,
                   avg(CASE WHEN status = 'success' THEN 1.0 ELSE 0.0 END)
                       FILTER (WHERE created_at <= now() - interval '24 hours') AS okb
            FROM playback_events
            WHERE created_at > now() - interval '8 days'
              -- 'scene' i 'movie' to nie serwisy: wysyla je obcy klient na naszym API
              -- ("player_resolve_failed", nie ma tego w kodzie apki), zawsze 0% (GOON-AE).
              AND origin NOT IN ('scene', 'movie')
              AND status <> 'abandoned'
              -- coalesce: sukces ma error_kind NULL, a NOT (... AND NULL) wycialby go z wyniku
              AND NOT (now() < :new_until AND coalesce(error_kind, '') = ANY(:new_kinds))
            GROUP BY 1
            """
        ),
        {"new_until": _NEW_KINDS_UNTIL, "new_kinds": _NEW_KINDS},
    ).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        att24 = int(r.att24 or 0)
        if att24 < _PLAYBACK_MIN_ATTEMPTS or r.ok24 is None:
            continue
        ok24 = float(r.ok24)
        okb = float(r.okb) if r.okb is not None else None
        attb = int(r.attb or 0)
        bucket = None
        if ok24 < 0.3:
            bucket, level = "lt30", "error"
        elif ok24 < 0.6 and okb is not None and attb >= _PLAYBACK_MIN_BASE_ATTEMPTS and okb - ok24 >= 0.25:
            bucket, level = "lt60", "warning"
        if not bucket:
            continue
        base_txt = f", tydzien wczesniej {okb*100:.0f}%" if okb is not None else ""
        out.append(
            {
                "origin": r.origin,
                "bucket": bucket,
                "ok24": round(ok24, 3),
                "att24": att24,
                "level": level,
                "message": f"playback-watchdog: {r.origin} {ok24*100:.0f}% udanych z {att24} prob w 24 h{base_txt}",
            }
        )
    return out


def check_silent_origins(session) -> list[dict[str, Any]]:
    """Serwis z wieloma zywymi zrodlami i ZERO udanych odtworzen w 7 dni.

    check_playback_health liczy tylko originy ze zdarzeniami (min. 30 w 24 h). hentaimama
    i xanimeporn padly tak, ze apka nie dochodzila do odtwarzacza (503 z resolve, pobieranie
    pliku w WebView), wiec przez miesiac nie mialy ani jednego wiersza i nic nie alarmowalo
    (2026-10-15). Od tego dnia resolve zapisuje tez bledy serwera, ale serwis, ktorego
    nikt nie odtwarza z innego powodu, i tak bylby niewidoczny. Prog 300 zrodel: w dniu
    wdrozenia lapalo dokladnie te dwa serwisy.
    """
    rows = session.execute(
        text(
            """
            WITH big AS (
                SELECT origin, count(*) AS live
                FROM playback_sources
                WHERE dead_at IS NULL
                GROUP BY origin
                HAVING count(*) >= :min_live
            ), ev AS (
                SELECT origin,
                       count(*) AS att,
                       count(*) FILTER (WHERE status = 'success') AS ok
                FROM playback_events
                WHERE created_at > now() - interval '7 days'
                  AND status <> 'abandoned'
                GROUP BY origin
            )
            SELECT big.origin, big.live, coalesce(ev.att, 0) AS att
            FROM big LEFT JOIN ev ON ev.origin = big.origin
            WHERE coalesce(ev.ok, 0) = 0
            """
        ),
        {"min_live": _SILENT_MIN_LIVE},
    ).all()
    return [
        {
            "origin": r.origin,
            "bucket": "zero7d",
            "live": int(r.live),
            "att7d": int(r.att),
            "level": "error",
            "message": (
                f"playback-watchdog: {r.origin} 0 udanych odtworzen w 7 dni "
                f"({int(r.att)} prob, {int(r.live)} zywych zrodel)"
            ),
        }
        for r in rows
    ]


def check_webview_shift(session) -> list[dict[str, Any]]:
    """Odtwarzanie przeszlo z natywnego playera na WebView strony hostera.

    check_playback_health tego nie widzi, bo WebView tez konczy sie sukcesem, tylko z
    reklamami i bez wyboru jakosci. Filmy maja ZAWSZE zapas w WebView (playback.py), wiec
    smierc ich ekstraktora wyglada wlasnie tak; dla scen to samo przy padnietym resolverze na
    telefonie. Originy grajace z zalozenia przez WebView maja niski udzial natywny tez w bazie,
    wiec nie alarmuja (przeglad 2026-11-09)."""
    rows = session.execute(
        text(
            """
            SELECT origin,
                   count(*) FILTER (WHERE recent) AS att24,
                   count(*) FILTER (WHERE recent AND wv) AS wv24,
                   count(*) FILTER (WHERE NOT recent) AS attb,
                   count(*) FILTER (WHERE NOT recent AND wv) AS wvb
            FROM (
                SELECT origin,
                       created_at > now() - interval '24 hours' AS recent,
                       (via = 'webview' OR via = 'page' OR via LIKE '%>wv') AS wv
                FROM playback_events
                WHERE created_at > now() - interval '8 days'
                  AND coalesce(via, '') <> ''
                  AND origin NOT IN ('scene', 'movie')
                  -- udzial WebView w odtworzeniach: od 22.11.2026 WebView zglasza tez wyjscia
                  -- i strony bez filmu, ktore dotad nie mialy wiersza; licza sie tylko sukcesy
                  AND status = 'success'
            ) e
            GROUP BY 1
            """
        )
    ).all()
    out: list[dict[str, Any]] = []
    for r in rows:
        att24, attb = int(r.att24 or 0), int(r.attb or 0)
        if att24 < _WV_SHIFT_MIN_ATTEMPTS or attb < _WV_SHIFT_MIN_BASE:
            continue
        native24 = 1 - int(r.wv24 or 0) / att24
        nativeb = 1 - int(r.wvb or 0) / attb
        if nativeb < _WV_SHIFT_BASE_NATIVE or native24 > _WV_SHIFT_NOW_NATIVE:
            continue
        out.append(
            {
                "origin": r.origin,
                "bucket": "webview_shift",
                "native24": round(native24, 3),
                "att24": att24,
                "level": "error",
                "message": (
                    f"playback-watchdog: {r.origin} natywnie tylko {native24*100:.0f}% z {att24} "
                    f"odtworzen w 24 h (tydzien wczesniej {nativeb*100:.0f}%), reszta przez WebView: "
                    "ekstraktor albo resolver padl"
                ),
            }
        )
    return out


def _emit(items: list[dict[str, Any]], *, kind: str, key: str, sub: str) -> None:
    try:
        import sentry_sdk
    except Exception:  # pragma: no cover
        return
    for x in items:
        try:
            with sentry_sdk.push_scope() as scope:
                scope.level = x["level"]
                scope.set_tag("watchdog_kind", kind)
                scope.set_tag("watchdog_origin", str(x.get(key)))
                for k, v in x.items():
                    if k not in ("message", "level"):
                        scope.set_extra(k, v)
                scope.fingerprint = [kind, str(x.get(key)), str(x.get(sub))]
                sentry_sdk.capture_message(x["message"])
        except Exception:  # pragma: no cover
            log.exception("quality-watchdog: Sentry capture failed")


def run_quality_watchdogs(*, to_sentry: bool = True) -> dict[str, Any]:
    with session_scope() as s:
        listing = check_listing_health(s)
        parser = check_parser_quality(s)
        playback = check_playback_health(s) + check_silent_origins(s) + check_webview_shift(s)
    for group, name in ((listing, "listing"), (parser, "parser"), (playback, "playback")):
        for x in group:
            log.warning("quality-watchdog [%s]: %s", name, x["message"])
    if to_sentry:
        _emit(listing, kind="listing-watchdog", key="sitetag", sub="problem")
        _emit(parser, kind="parser-watchdog", key="origin", sub="metric")
        _emit(playback, kind="playback-watchdog", key="origin", sub="bucket")
    summary = {"listing": len(listing), "parser": len(parser), "playback": len(playback)}
    if not any(summary.values()):
        log.info("quality-watchdog: bez uwag")
    return {"summary": summary, "listing": listing, "parser": parser, "playback": playback}
