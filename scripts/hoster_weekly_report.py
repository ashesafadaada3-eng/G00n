"""Cotygodniowy przeglad zrodel odtwarzania: najwiekszy odsetek bledow i najwolniejsze.

Prosba Jana 16.11.2026. Zadanie cykliczne w poniedziałek rano (Claude, scheduled task)
odpala to na workerze i wkleja wynik do Notion "Goon TODO". Tylko odczyt.

Uzycie (na VPS): docker compose exec -T worker python3 scripts/hoster_weekly_report.py [--min 30]

Porazka liczy sie jak w rankingu (app/playback_rank.py), razem z bledami resolvera na
telefonie. Czas: total_ms (od tapniecia), a gdy go brak, ttff_ms.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone

from sqlalchemy import text

from app.db import session_scope

_ORIGINS_SQL = """
    WITH cur AS (
        SELECT origin,
            count(*) AS attempts,
            count(DISTINCT device_id) AS devices,
            count(*) FILTER (WHERE status = 'success') AS ok,
            count(total_ms) AS with_total,
            percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce(total_ms, ttff_ms))
                FILTER (WHERE status = 'success') AS p50_ms
        FROM playback_events
        WHERE created_at > now() - interval '7 days' AND status <> 'abandoned'
        GROUP BY origin
    ), prev AS (
        SELECT origin, count(*) AS attempts, count(*) FILTER (WHERE status = 'success') AS ok
        FROM playback_events
        WHERE created_at > now() - interval '14 days' AND created_at <= now() - interval '7 days'
          AND status <> 'abandoned'
        GROUP BY origin
    )
    SELECT cur.*, prev.attempts AS prev_attempts, prev.ok AS prev_ok
    FROM cur LEFT JOIN prev USING (origin)
    WHERE cur.attempts >= :min
"""

_ERRORS_SQL = """
    SELECT origin, coalesce(error_kind, '?') AS kind, coalesce(hoster, '') AS hoster,
        count(*) AS n, min(left(coalesce(error_detail, ''), 120)) AS sample
    FROM playback_events
    WHERE created_at > now() - interval '7 days' AND status = 'error'
      AND origin = ANY(:origins)
    GROUP BY 1, 2, 3
    ORDER BY n DESC
"""


# Tempo i udzial kazdej drogi odtwarzania (via) w originie, ten tydzien wobec poprzedniego.
# Sama mediana originu ukrywa zmiane drogi: sxyprn 3,1 -> 4,2 s wygladal niewinnie, a co trzecie
# odtworzenie przeszlo na droge 6,8 s (22.11.2026). ttff_ms, bo total_ms jest dopiero od 16.11.
_VIA_SQL = """
    SELECT origin, coalesce(via, '-') AS via,
        count(*) FILTER (WHERE wk = 0) AS n0,
        count(*) FILTER (WHERE wk = 1) AS n1,
        count(*) FILTER (WHERE wk = 0 AND status = 'success') AS ok0,
        count(*) FILTER (WHERE wk = 1 AND status = 'success') AS ok1,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY ttff_ms)
            FILTER (WHERE wk = 0 AND status = 'success') AS p0,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY ttff_ms)
            FILTER (WHERE wk = 1 AND status = 'success') AS p1,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY ttff_ms)
            FILTER (WHERE wk = 2 AND status = 'success') AS p2
    FROM (
        SELECT origin, via, status, ttff_ms,
            CASE WHEN created_at > now() - interval '7 days' THEN 0
                 WHEN created_at > now() - interval '14 days' THEN 1 ELSE 2 END AS wk
        FROM playback_events
        WHERE created_at > now() - interval '21 days' AND status <> 'abandoned'
          AND origin = ANY(:origins)
    ) e
    GROUP BY 1, 2
"""

# Proby bez wyniku (od OTA z 22.11.2026): wyjscie przed pierwsza klatka wg etapu plus bledy,
# ktore wczesniej nie zostawialy wiersza (strona bez filmu, blad sieci WebView, limit startu).
_SILENT_KINDS = ["webview_no_url", "webview_net", "stall", "no_links", "resolve_client"]
_SILENT_SQL = """
    SELECT origin,
        count(*) AS all_n,
        count(*) FILTER (WHERE status = 'abandoned') AS ab,
        count(*) FILTER (WHERE status = 'error' AND error_kind = ANY(:kinds)) AS silent_err,
        string_agg(DISTINCT CASE WHEN status = 'abandoned' THEN error_kind END, ',') AS stages
    FROM playback_events
    WHERE created_at > now() - interval '7 days'
    GROUP BY origin
    HAVING count(*) >= :min
"""
_STAGES_SQL = """
    SELECT origin, coalesce(error_kind, '?') AS stage, count(*) AS n,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY total_ms) AS wait_ms
    FROM playback_events
    WHERE created_at > now() - interval '7 days' AND status = 'abandoned'
      AND origin = ANY(:origins)
    GROUP BY 1, 2
    ORDER BY n DESC
"""
# Prog zmiany tempa i drogi, zeby raport nie lapal szumu.
_SPEED_MIN_OK = 20
_SPEED_REL = 0.30
_SPEED_ABS_MS = 1000
_SHARE_PP = 15


def _speed_and_route_lines(session, origins: list[str]) -> list[str]:
    """Drogi, ktore zwolnily o 30% i co najmniej 1 s, oraz przesuniecia udzialu drog o 15 pp.

    Zwolnienie liczymy wobec wolniejszego z dwoch poprzednich tygodni: porntrex proxy 3,1 -> 5,9 s
    (22.11.2026) wygladal na zwolnienie, a dwa tygodnie wczesniej bylo 5,3 s, czyli szum."""
    by_origin: dict[str, list] = {}
    for r in session.execute(text(_VIA_SQL), {"origins": origins}):
        by_origin.setdefault(r.origin, []).append(r)
    lines: list[str] = []
    for origin in sorted(by_origin):
        vias = by_origin[origin]
        tot0 = sum(v.n0 for v in vias) or 1
        tot1 = sum(v.n1 for v in vias) or 1
        notes: list[str] = []
        for v in sorted(vias, key=lambda x: -x.n0):
            s0, s1 = 100.0 * v.n0 / tot0, 100.0 * v.n1 / tot1
            base = max(p for p in (v.p1, getattr(v, "p2", None)) if p) if v.p1 else None
            if (v.ok0 >= _SPEED_MIN_OK and v.ok1 >= _SPEED_MIN_OK and v.p0 and base
                    and v.p0 - base >= _SPEED_ABS_MS and v.p0 >= base * (1 + _SPEED_REL)):
                notes.append(f"{v.via} wolniej {v.p1 / 1000:.1f} -> {v.p0 / 1000:.1f} s")
            if abs(s0 - s1) >= _SHARE_PP and max(v.n0, v.n1) >= _SPEED_MIN_OK:
                p0 = f", start {v.p0 / 1000:.1f} s" if v.p0 else ""
                notes.append(f"{v.via} udzial {s1:.0f}% -> {s0:.0f}%{p0}")
        if notes:
            lines.append(f"- {origin}: " + "; ".join(notes))
    return lines


def _silent_lines(session, min_attempts: int, top: int) -> list[str]:
    rows = [
        r for r in session.execute(text(_SILENT_SQL), {"kinds": _SILENT_KINDS, "min": min_attempts})
        if (r.ab or 0) + (r.silent_err or 0) > 0
    ]
    if not rows:
        return ["- brak danych (apka wysyla te zdarzenia od OTA z 22.11.2026)"]
    rows.sort(key=lambda r: -((r.ab + r.silent_err) / r.all_n))
    rows = rows[:top]
    stages: dict[str, list] = {}
    for s in session.execute(text(_STAGES_SQL), {"origins": [r.origin for r in rows]}):
        stages.setdefault(s.origin, []).append(s)
    out = []
    for r in rows:
        st = ", ".join(
            f"{s.stage} x{s.n}" + (f" (czekal {s.wait_ms / 1000:.0f} s)" if s.wait_ms else "")
            for s in stages.get(r.origin, [])[:4]
        )
        out.append(
            f"- {r.origin}: {_pct(r.ab + r.silent_err, r.all_n)} z {r.all_n} prob bez filmu "
            f"(przerwane {r.ab}, bledy dotad niewidoczne {r.silent_err})" + (f"; etapy: {st}" if st else "")
        )
    return out


def _pct(ok: int, n: int) -> str:
    return f"{100.0 * ok / n:.0f}%" if n else "?"


def build_report(session, min_attempts: int = 30, top: int = 15) -> str:
    rows = list(session.execute(text(_ORIGINS_SQL), {"min": min_attempts}))
    if not rows:
        return f"Brak originow z co najmniej {min_attempts} probami w 7 dni."
    by_fail = sorted(rows, key=lambda r: (r.ok / r.attempts, -r.attempts))[:top]
    errors: dict[str, list] = {}
    for e in session.execute(text(_ERRORS_SQL), {"origins": [r.origin for r in by_fail]}):
        errors.setdefault(e.origin, []).append(e)

    total = sum(r.attempts for r in rows)
    with_total = sum(r.with_total for r in rows)
    day = datetime.now(timezone.utc).date().isoformat()
    out = [
        f"Przeglad zrodel {day}: 7 dni, originy z co najmniej {min_attempts} probami "
        f"({len(rows)} originow, {total} prob, czas od tapniecia w {100.0 * with_total / total:.0f}%).",
        "",
        "Najwiecej bledow (udane teraz, tydzien wczesniej; mediana startu):",
    ]
    for r in by_fail:
        prev = _pct(r.prev_ok or 0, r.prev_attempts or 0) if r.prev_attempts else "brak"
        p50 = f"{r.p50_ms / 1000:.1f} s" if r.p50_ms is not None else "?"
        line = (
            f"- {r.origin}: {_pct(r.ok, r.attempts)} z {r.attempts} prob na {r.devices} urz. "
            f"(tydzien wczesniej {prev}), start {p50}"
        )
        errs = errors.get(r.origin, [])[:3]
        if errs:
            parts = []
            for e in errs:
                where = f" przez {e.hoster}" if e.hoster else ""
                sample = f": {e.sample}" if e.sample else ""
                parts.append(f"{e.kind}{where} x{e.n}{sample}")
            line += "; bledy: " + " | ".join(parts)
        out.append(line)

    slow = sorted((r for r in rows if r.p50_ms is not None), key=lambda r: -r.p50_ms)[:5]
    out += ["", "Najwolniejszy start (mediana udanych):"]
    out += [f"- {r.origin}: {r.p50_ms / 1000:.1f} s ({r.attempts} prob, udane {_pct(r.ok, r.attempts)})" for r in slow]

    route = _speed_and_route_lines(session, [r.origin for r in rows])
    out += ["", "Zmiany tempa i drogi odtwarzania (tydzien wczesniej -> teraz, mediana od otwarcia odtwarzacza):"]
    out += route or ["- bez zmian powyzej progu (30% i 1 s albo 15 pp udzialu)"]

    out += ["", "Proby bez filmu (przerwane przed pierwsza klatka i bledy dotad bez wiersza):"]
    out += _silent_lines(session, min_attempts, top)
    return "\n".join(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=int, default=30, help="minimum prob originu w 7 dni")
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()
    with session_scope() as session:
        print(build_report(session, args.min, args.top))


if __name__ == "__main__":
    main()
