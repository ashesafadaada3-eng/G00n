"""Kolejnosc zrodel od najszybszego, osobno dla kazdego urzadzenia (prosba Jana 16.11.2026).

Koszt zrodla to oczekiwany czas do odtwarzania w sekundach:

    czas_startu + (1 - skutecznosc) * FAIL_PENALTY_S

Nieudana proba kosztuje mniej wiecej FAIL_PENALTY_S (czekanie, powrot, wybor innego
linku), wiec zrodlo szybkie, ale zawodne spada pod wolniejsze i pewne.

Skutecznosc i czas originu to trzy warstwy: punkt wyjscia (UNKNOWN_RATE i typowy czas
startu ze wszystkich originow), origin na wszystkich urzadzeniach (playback_events, 14 dni)
i origin na tym urzadzeniu (30 dni, tyle trzyma retencja). Kazda warstwa przesuwa poprzednia tym
mocniej, im wiecej ma prob (srednia z wirtualnymi probami GLOBAL_PRIOR i DEVICE_PRIOR).
Nowe urzadzenie dostaje wiec kolejnosc wspolna, a z kazda proba coraz bardziej wlasna
(blokada operatora, wolna siec do konkretnego CDN). Punkt wyjscia jest celowo nizszy od
sredniej (tuby graja w ok. 96%): origin, ktorego prawie nikt nie gral, czesciej jest
zepsuty niz swietny, wiec staje za sprawdzonymi, a nie przed nimi.

Czas: total_ms (od tapniecia, od 2026-11-16), dla starszych pingow ttff_ms (od otwarcia
playera, bez resolve). Blad resolvera na telefonie ('resolver') liczy sie jako porazka,
inaczej niz w source_stats: WebView po nim teoretycznie moze zagrac, ale z 755 takich bledow
w 14 dni do 16.11.2026 tylko 5 mialo w ciagu 5 minut sukces tej samej sceny na tym samym
urzadzeniu. Dla uzytkownika to captcha albo strona z reklamami (pandamovies:luluvido: 314
z 369 prob w tydzien), a pominiecie ich robilo z takiego hostera jeden z najlepszych.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

FAIL_PENALTY_S = 20.0
UNKNOWN_RATE = 0.8
# Wirtualne proby: przy 10 pojedyncza porazka na urzadzeniu nie przestawia voe za mixdrop
# (koszty 4,0 i 6,8 s), dwie juz tak (tests/test_playback_rank.py).
GLOBAL_PRIOR = 10.0
DEVICE_PRIOR = 10.0
GLOBAL_WINDOW_DAYS = 14
DEVICE_WINDOW_DAYS = 30
_GLOBAL_TTL_S = 600.0
# Bez telemetrii w ogole (pusta baza, testy): typowy czas startu [s].
_DEFAULT_TIME_S = 5.0
# Wspolny identyfikator starych paczek bez X-Device-Id: to wielu ludzi naraz, nie jedno urzadzenie.
_SHARED_DEVICES = {"legacy-shared"}

_STATS_SQL = """
    SELECT origin,
        count(*) AS attempts,
        count(*) FILTER (WHERE status = 'success') AS successes,
        count(coalesce(total_ms, ttff_ms)) FILTER (WHERE status = 'success') AS timed,
        percentile_cont(0.5) WITHIN GROUP (ORDER BY coalesce(total_ms, ttff_ms))
            FILTER (WHERE status = 'success') AS median_ms
    FROM playback_events
    WHERE created_at > now() - make_interval(days => :days)
      -- wyjscie przed pierwsza klatka to nie porazka zrodla (status od 22.11.2026)
      AND status <> 'abandoned'
      {device_filter}
    GROUP BY origin
"""


@dataclass(frozen=True)
class Stat:
    attempts: int
    successes: int
    timed: int
    median_s: float | None


@dataclass(frozen=True)
class Estimate:
    rate: float
    time_s: float

    @property
    def cost(self) -> float:
        return self.time_s + (1.0 - self.rate) * FAIL_PENALTY_S


def blend(prior: Estimate, stat: Stat | None, weight: float) -> Estimate:
    """Przesuwa `prior` w strone `stat` tym mocniej, im wiecej prob (weight = wirtualne proby)."""
    if stat is None or stat.attempts <= 0:
        return prior
    rate = (stat.successes + weight * prior.rate) / (stat.attempts + weight)
    time_s = prior.time_s
    if stat.timed > 0 and stat.median_s is not None:
        time_s = (stat.timed * stat.median_s + weight * prior.time_s) / (stat.timed + weight)
    return Estimate(rate, time_s)


def baseline(stats: dict[str, Stat]) -> Estimate:
    """Punkt wyjscia: UNKNOWN_RATE i sredni czas startu wazony liczba udanych prob."""
    timed = [(s.timed, s.median_s) for s in stats.values() if s.timed and s.median_s is not None]
    n = sum(t for t, _ in timed)
    return Estimate(UNKNOWN_RATE, sum(t * m for t, m in timed) / n if n else _DEFAULT_TIME_S)


class Ranker:
    def __init__(self, global_stats: dict[str, Stat], device_stats: dict[str, Stat]):
        self.base = baseline(global_stats)
        self.global_stats = global_stats
        self.device_stats = device_stats
        self._costs: dict[str, float] = {}

    def estimate(self, origin: str) -> Estimate:
        shared = blend(self.base, self.global_stats.get(origin), GLOBAL_PRIOR)
        return blend(shared, self.device_stats.get(origin), DEVICE_PRIOR)

    def cost(self, origin: str | None) -> float:
        key = origin or ""
        if key not in self._costs:
            self._costs[key] = self.estimate(key).cost
        return self._costs[key]


def _load(session: Session, days: int, device_id: str | None = None) -> dict[str, Stat]:
    sql = _STATS_SQL.format(device_filter="AND device_id = :device" if device_id else "")
    params: dict = {"days": days}
    if device_id:
        params["device"] = device_id
    return {
        r.origin: Stat(
            attempts=int(r.attempts),
            successes=int(r.successes),
            timed=int(r.timed),
            median_s=float(r.median_ms) / 1000.0 if r.median_ms is not None else None,
        )
        for r in session.execute(text(sql), params)
    }


_cache: dict = {"at": 0.0, "stats": None}
_lock = threading.Lock()


def _global_stats(session: Session) -> dict[str, Stat]:
    with _lock:
        if _cache["stats"] is not None and time.monotonic() - _cache["at"] < _GLOBAL_TTL_S:
            return _cache["stats"]
    stats = _load(session, GLOBAL_WINDOW_DAYS)  # ok. 0,1 s na prodzie (16.11.2026)
    with _lock:
        _cache.update(at=time.monotonic(), stats=stats)
    return stats


def ranker_for(session: Session, device_id: str | None) -> Ranker:
    """Ranker dla urzadzenia. Blad telemetrii nie moze zepsuc strony sceny: wtedy pusta
    statystyka, czyli kolejnosc rozstrzyga reszta klucza sortowania."""
    try:
        with session.begin_nested():
            shared = _global_stats(session)
            own = (
                _load(session, DEVICE_WINDOW_DAYS, device_id)
                if device_id and device_id not in _SHARED_DEVICES
                else {}
            )
        return Ranker(shared, own)
    except Exception:
        log.warning("playback_rank: statystyki niedostepne", exc_info=True)
        return Ranker({}, {})
