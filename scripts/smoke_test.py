"""Codzienny smoke test, uruchamiany przez systemd timer (04:00 UTC, deploy/goon-smoke.*).

Sprawdza to, czego nie widzi telemetria odtwarzania:

1. **Canary ekstraktorow** (~30-60 s): per serwis kilka zywych PlaybackSource przez
   try_extract() i HEAD na pierwszy stream_url. Alarm, gdy padna wszystkie probki.
2. **Miniatury** (~10 s): 3 losowe thumbnail_url per serwis, HEAD. Alarm, gdy ponad polowa
   nie odpowiada 2xx.

Metryki bazy (nowe sceny, przebiegi, martwe zrodla, pokrycie) wyciete 2026-10-25: dublowaly
ingest_watchdog i quality_watchdog w workerze i dawaly podwojne alerty.

Raport: tabela na stdout (journalctl -u goon-smoke) i jedna wiadomosc w Sentry
(error przy FAIL, warning przy WARN, info gdy zielono). Kod wyjscia 0, chyba ze --strict.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_scope
from app.extractors import HosterDead, TubePageError, try_extract
from app.models.playback_source import PlaybackSource

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("smoke")

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


# ---------- result aggregation ----------


@dataclass
class CheckResult:
    name: str
    status: str  # OK / WARN / FAIL / SKIP
    detail: str = ""
    elapsed: float = 0.0

    @property
    def emoji(self) -> str:
        return {"OK": "+", "WARN": "!", "FAIL": "X", "SKIP": "-"}.get(self.status, "?")

    def line(self) -> str:
        return f"  [{self.emoji}] {self.name:38s} {self.status:5s} {self.elapsed:5.1f}s {self.detail}"


@dataclass
class Report:
    extractors: list[CheckResult] = field(default_factory=list)
    thumbs: list[CheckResult] = field(default_factory=list)
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def all_checks(self) -> list[CheckResult]:
        return self.extractors + self.thumbs

    @property
    def failed(self) -> list[CheckResult]:
        return [c for c in self.all_checks if c.status == "FAIL"]

    @property
    def warned(self) -> list[CheckResult]:
        return [c for c in self.all_checks if c.status == "WARN"]

    def summary_line(self) -> str:
        total = len(self.all_checks)
        ok = sum(1 for c in self.all_checks if c.status == "OK")
        warn = len(self.warned)
        fail = len(self.failed)
        skip = sum(1 for c in self.all_checks if c.status == "SKIP")
        return f"checks={total} ok={ok} warn={warn} fail={fail} skip={skip}"


# ---------- 1. CANARY EXTRACTORS ----------


def _pick_canary_samples(per_origin: int = 3) -> dict[tuple[str, str], list[str]]:
    """Zwraca dict (origin, sitetag) → [page_url, ...], N losowych alive
    PlaybackSource per origin. Multi-sample żeby pojedynczy dead URL nie
    falszował alarmu (canary considered failed gdy WSZYSTKIE N samples fail).

    Filtr last_seen >= 30d: worker scrape loop aktualizuje last_seen_at gdy
    re-scrapuje page'a. Stare URL-e (np. hqporner sceny sprzed kilku miesięcy)
    mogą być 404 nawet bez dead_at (bo nikt nie kliknął Watch). Sampling tylko
    z "świeżych" eliminuje false positives, chcemy testować że *aktualnie
    aktywne* sceny działają."""
    out: dict[tuple[str, str], list[str]] = {}
    cutoff = datetime.now(UTC) - timedelta(days=30)
    with session_scope() as s:
        origins = s.execute(
            select(PlaybackSource.origin)
            .where(PlaybackSource.dead_at.is_(None))
            .where(
                (PlaybackSource.origin.like("pornapp:%"))
                | (PlaybackSource.origin.like("tube:%"))
            )
            .group_by(PlaybackSource.origin)
        ).scalars().all()

        for origin in origins:
            rows = s.execute(
                select(PlaybackSource.page_url)
                .where(PlaybackSource.origin == origin)
                .where(PlaybackSource.dead_at.is_(None))
                .where(PlaybackSource.last_seen_at >= cutoff)
                .order_by(func.random())
                .limit(per_origin)
            ).scalars().all()
            sitetag = origin.split(":", 1)[1]
            out[(origin, sitetag)] = [u for u in rows if u]
    return out


def _try_one_canary(sitetag: str, page_url: str) -> tuple[str, str]:
    """Pojedyncza próba extract + HEAD-check. Zwraca (status, detail).
    Status: OK / WARN / FAIL. Caller agreguje N prób per origin."""
    try:
        sources = try_extract(sitetag, page_url)
    except HosterDead as e:
        return "WARN", f"HosterDead: {str(e)[:60]}"
    except TubePageError as e:
        status = "WARN" if e.status_code in (404, 410) else "FAIL"
        return status, f"TubePageError HTTP {e.status_code}"
    except Exception as e:
        return "FAIL", f"{type(e).__name__}: {str(e)[:60]}"

    if not sources:
        return "WARN", "no sources (extractor None)"

    directs = [s for s in sources if s.link and s.type != "hoster"]
    hosters = [s for s in sources if s.type == "hoster"]

    if not directs:
        return "OK", f"{len(hosters)} hoster-only (WebView fallback)"

    first = directs[0]
    try:
        with httpx.Client(timeout=15, follow_redirects=True) as client:
            r = client.head(
                first.link,
                headers={
                    "User-Agent": DEFAULT_UA,
                    "Referer": first.referer or page_url,
                },
            )
            head_status = r.status_code
            if head_status >= 400:
                r = client.get(
                    first.link,
                    headers={
                        "User-Agent": DEFAULT_UA,
                        "Referer": first.referer or page_url,
                        "Range": "bytes=0-1024",
                    },
                )
                head_status = r.status_code
    except Exception as e:
        return "WARN", f"{len(directs)}d, HEAD err {type(e).__name__}"

    if head_status in (200, 206):
        return "OK", f"{len(directs)}d/{len(hosters)}h, HEAD {head_status} {first.quality or '?'}"
    return "WARN", f"{len(directs)}d, HEAD {head_status}"


def _check_canary_extractor_multi(
    origin: str, sitetag: str, page_urls: list[str], report: Report
) -> None:
    """Multi-sample: próbuje N URL-i, raportuje BEST result. Dampens single-URL
    flakiness (np. hqporner: 1 strona dead 404, reszta alive). Failure tylko gdy
    WSZYSTKIE N samples nie dają OK."""
    if not page_urls:
        report.extractors.append(CheckResult(
            f"extract: {origin}", "SKIP", "no alive playback_sources", 0.0,
        ))
        return

    t0 = time.time()
    results = [_try_one_canary(sitetag, url) for url in page_urls]
    elapsed = time.time() - t0

    # Best wins, OK > WARN > FAIL. Detail z pierwszej proby o zwycieskim statusie.
    statuses = [r[0] for r in results]
    status = next(s for s in ("OK", "WARN", "FAIL") if s in statuses)
    n_ok = statuses.count("OK")
    detail = f"[{n_ok}/{len(results)} OK] {results[statuses.index(status)][1]}"
    report.extractors.append(CheckResult(f"extract: {origin}", status, detail, elapsed))


def _run_canary_extractors(report: Report, *, samples_per_origin: int) -> None:
    samples = _pick_canary_samples(per_origin=samples_per_origin)
    log.info("canary: %d origins, %d samples/origin", len(samples), samples_per_origin)
    for (origin, sitetag), urls in samples.items():
        _check_canary_extractor_multi(origin, sitetag, urls, report)


# ---------- 2. THUMBNAIL HEALTH ----------


def _served_on_demand(thumb_url: str) -> bool:
    """Zapisane adresy, ktorych apka nie uzywa: podpis youporn wygasa (410), trafficdeposit
    rotuje (404). Serwujemy je przez /proxy/youporn-thumb i /proxy/sxyprn-thumb, ktore
    pobieraja swiezy adres ze strony, wiec sprawdzanie zapisanego dawalo stale WARN."""
    return ("ypncdn.com" in thumb_url and "hash=" in thumb_url) or "trafficdeposit.com" in thumb_url


def _check_thumbnails(report: Report, *, per_origin: int = 3) -> None:
    """Random sample N thumbnail URLs per origin + HEAD-check.

    Wysyła Referer=`<host>/` z page_url'a, hotlink-protected CDN-y (58img.top
    dla mypornerleak, trafficdeposit dla sxyprn, fastporndelivery dla hqporner)
    zwracają 403 bez właściwego Refererera, ale 200 z nim. Symulujemy realny
    request mobile WebView."""
    t0 = time.time()
    try:
        with session_scope() as s:
            origins = s.execute(
                select(PlaybackSource.origin)
                .where(PlaybackSource.thumbnail_url.is_not(None))
                .where(PlaybackSource.dead_at.is_(None))
                .group_by(PlaybackSource.origin)
            ).scalars().all()

            cutoff = datetime.now(UTC) - timedelta(days=30)
            per_origin_rows: dict[str, list[tuple[str, str]]] = {}
            for origin in origins:
                rows = s.execute(
                    select(PlaybackSource.thumbnail_url, PlaybackSource.page_url)
                    .where(PlaybackSource.origin == origin)
                    .where(PlaybackSource.thumbnail_url.is_not(None))
                    .where(PlaybackSource.dead_at.is_(None))
                    .where(PlaybackSource.last_seen_at >= cutoff)
                    .order_by(func.random())
                    .limit(per_origin)
                ).all()
                per_origin_rows[origin] = [(t, p) for t, p in rows if t and not _served_on_demand(t)]
    except Exception as e:
        report.thumbs.append(CheckResult(
            "thumbnails query", "FAIL", f"{type(e).__name__}: {e}", time.time() - t0
        ))
        return

    from urllib.parse import urlparse

    proxy_url = get_settings().brightdata_proxy_url
    with httpx.Client(timeout=10, follow_redirects=True) as client:
        for origin, rows in per_origin_rows.items():
            t1 = time.time()
            fail_n = 0
            for thumb_url, page_url in rows:
                # Referer = origin tube page'a (host root), hotlink protection
                # zwykle whitelistuje cały host, nie konkretny path.
                page_host = urlparse(page_url).hostname if page_url else None
                referer = f"https://{page_host}/" if page_host else ""
                headers = {"User-Agent": DEFAULT_UA}
                if referer:
                    headers["Referer"] = referer
                try:
                    r = client.head(thumb_url, headers=headers)
                    if r.status_code >= 400:
                        # CDN nie wspiera HEAD, GET z Range
                        r = client.get(
                            thumb_url,
                            headers={**headers, "Range": "bytes=0-128"},
                        )
                    if r.status_code in (401, 403, 429) and proxy_url:
                        # Jak /proxy/img: host odrzucil adres serwera (perverzija),
                        # apka dostaje obrazek przez zapasowe proxy.
                        with httpx.Client(timeout=15, follow_redirects=True, proxy=proxy_url) as pc:
                            r = pc.get(thumb_url, headers={**headers, "Range": "bytes=0-128"})
                    if r.status_code >= 400:
                        fail_n += 1
                except Exception:
                    fail_n += 1
            elapsed = time.time() - t1
            total = len(rows)
            if total == 0:
                continue
            if fail_n * 100 / total > 50:
                status, detail = "WARN", f"{fail_n}/{total} broken"
            else:
                status, detail = "OK", f"{total-fail_n}/{total} OK"
            report.thumbs.append(CheckResult(f"thumb: {origin}", status, detail, elapsed))


# ---------- main + sentry ----------


def _init_sentry() -> bool:
    """Init Sentry SDK, return True jeśli DSN jest ustawiony."""
    settings = get_settings()
    if not settings.sentry_dsn:
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.sentry_environment,
            traces_sample_rate=0.0,  # smoke ma własne timingi, nie potrzebujemy spanów
            integrations=[SqlalchemyIntegration()],
            release="goon-smoke@0.1.0",
        )
        return True
    except Exception as e:
        log.warning("sentry init failed: %s", e)
        return False


def _send_sentry(report: Report, sentry_enabled: bool) -> None:
    if not sentry_enabled:
        return
    try:
        import sentry_sdk
        failed = report.failed
        warned = report.warned
        if failed:
            level, tag = "error", "fail"
        elif warned:
            level, tag = "warning", "warn"
        else:
            level, tag = "info", "ok"

        lines = [
            f"Smoke test {tag.upper()}, {report.summary_line()}",
            f"started_at={report.started_at.isoformat()}",
        ]
        if failed:
            lines.append("\nFAIL:")
            for c in failed:
                lines.append(f"  - {c.name}: {c.detail}")
        if warned:
            lines.append("\nWARN:")
            for c in warned:
                lines.append(f"  - {c.name}: {c.detail}")

        with sentry_sdk.new_scope() as scope:
            scope.set_tag("smoke_test", tag)
            scope.set_tag("smoke_fail_count", len(failed))
            scope.set_tag("smoke_warn_count", len(warned))
            sentry_sdk.capture_message("\n".join(lines), level=level)
        log.info("sentry message sent (level=%s)", level)
    except Exception as e:
        log.warning("sentry send failed: %s\n%s", e, traceback.format_exc())


def _print_report(report: Report) -> None:
    elapsed_total = (datetime.now(UTC) - report.started_at).total_seconds()
    print()
    print("=" * 80)
    print(f"Goon smoke test, {report.started_at.isoformat()}")
    print(f"  {report.summary_line()} elapsed={elapsed_total:.1f}s")
    print("=" * 80)

    print("\n[Canary extractors]")
    for c in report.extractors:
        print(c.line())

    print("\n[Thumbnails]")
    for c in report.thumbs:
        print(c.line())
    print()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--samples-per-origin", type=int, default=3,
        help="Ile losowych PlaybackSource testować per origin (default 3). "
             "Multi-sample żeby pojedynczy dead URL nie falszował alarmu, canary "
             "considered failed gdy WSZYSTKIE N samples fail.",
    )
    ap.add_argument(
        "--thumbs-per-origin", type=int, default=3,
        help="Ile thumbnail URLs sprawdzać per origin (default 3)",
    )
    ap.add_argument(
        "--skip-extractors", action="store_true",
        help="Pomiń canary extractor testy (np. sam test miniatur)",
    )
    ap.add_argument(
        "--skip-thumbs", action="store_true",
        help="Pomiń HEAD-check thumbnails",
    )
    ap.add_argument(
        "--strict", action="store_true",
        help="Exit 1 gdy any FAIL/WARN (default: zawsze 0 żeby timer się nie psuł)",
    )
    args = ap.parse_args()

    sentry_enabled = _init_sentry()
    log.info("sentry_enabled=%s", sentry_enabled)

    report = Report()

    # 1. Canary extractors
    if not args.skip_extractors:
        _run_canary_extractors(report, samples_per_origin=args.samples_per_origin)

    # 2. Thumbnails
    if not args.skip_thumbs:
        _check_thumbnails(report, per_origin=args.thumbs_per_origin)

    _print_report(report)
    _send_sentry(report, sentry_enabled)

    if args.strict and (report.failed or report.warned):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
