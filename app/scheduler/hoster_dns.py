"""Zrodla filmow u hosterow, ktorych domena zniknela z DNS: chowamy je, gdy wroci, oddajemy.

luluvido.com od ok. 11.11.2026 i luluvid.com od ok. 16.11.2026 nie maja rekordu A (luluvido
zostal sam wpis NS, luluvid nic). W bazie wisialo jako zywe ok. 99 tys. zrodel w 58 tys.
filmow (39 bez innego zrodla), a w apce kazde konczylo sie "embed fetch fail: Network request
failed". Decyzja Jana 21.11.2026: chowac z mozliwoscia powrotu, jak paradisehill_cdn.

Chowamy tylko hosty z WATCHED, bo na nie jest zgoda. Inne znikniete domeny z co najmniej
_REPORT_MIN zywymi zrodlami ida do logu jako ostrzezenie (Sentry), bez zmian w bazie.

Martwa domena: getaddrinfo trzy razy z rzedu konczy sie "brak takiej nazwy" albo "brak
adresu", a domeny kontrolne sie rozwiazuja (awaria resolvera na serwerze nie moze schowac
polowy katalogu). Chwilowy blad resolvera (EAI_AGAIN) nic nie rozstrzyga. Zrodla wracaja po
pierwszym udanym rozwiazaniu; dead_reason ma host po dwukropku, wiec zdejmujemy tylko swoje
oznaczenia.
"""
from __future__ import annotations

import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import text

from app.db import session_scope

log = logging.getLogger(__name__)

REASON = "hoster-dns-dead"
WATCHED = frozenset({"luluvido.com", "luluvid.com"})
_CONTROL = ("google.com", "cloudflare.com")
_REPORT_MIN = 200
_RETRIES = 3
_RETRY_PAUSE_SEC = 5.0
_DEAD_ERRNOS = frozenset(
    e for e in (getattr(socket, "EAI_NONAME", None), getattr(socket, "EAI_NODATA", None)) if e is not None
)
# Host z embed_url bez "www.", malymi literami. "\:" to dwukropek, ktory text() SQLAlchemy
# wzialby inaczej za parametr ":www".
_HOST_SQL = r"lower(substring(embed_url from '^https?://(?\:www\.)?([^/:?#]+)'))"


def resolves(host: str) -> bool | None:
    """True: ma adres. False: DNS mowi, ze nazwy albo adresu nie ma. None: nie wiadomo."""
    try:
        socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        return True
    except socket.gaierror as e:
        return False if e.errno in _DEAD_ERRNOS else None
    except OSError:
        return None


def is_dead(host: str, *, retries: int = _RETRIES, pause: float = _RETRY_PAUSE_SEC) -> bool:
    for i in range(retries):
        if resolves(host) is not False:
            return False
        if i + 1 < retries:
            time.sleep(pause)
    return True


def _live_hosts(session) -> dict[str, int]:
    rows = session.execute(
        text(
            f"SELECT {_HOST_SQL} AS host, count(*) FROM movie_playback_sources "
            "WHERE dead_at IS NULL AND embed_url IS NOT NULL GROUP BY 1"
        )
    ).all()
    return {h: int(n) for h, n in rows if h}


def _hidden_reasons(session) -> list[str]:
    return list(
        session.execute(
            text(
                "SELECT DISTINCT dead_reason FROM movie_playback_sources "
                "WHERE dead_at IS NOT NULL AND dead_reason LIKE :p"
            ),
            {"p": REASON + ":%"},
        ).scalars()
    )


def _mark(session, host: str) -> int:
    return session.execute(
        text(
            "UPDATE movie_playback_sources SET dead_at = now(), dead_reason = :r "
            f"WHERE dead_at IS NULL AND embed_url IS NOT NULL AND {_HOST_SQL} = :h"
        ),
        {"r": f"{REASON}:{host}", "h": host},
    ).rowcount or 0


def _revive(session, reason: str) -> int:
    return session.execute(
        text(
            "UPDATE movie_playback_sources SET dead_at = NULL, dead_reason = NULL "
            "WHERE dead_reason = :r"
        ),
        {"r": reason},
    ).rowcount or 0


def run_hoster_dns_watch() -> dict:
    if not all(resolves(h) for h in _CONTROL):
        log.warning("hoster-dns: domeny kontrolne sie nie rozwiazuja, pomijam przebieg")
        return {"skipped": "resolver", "marked": 0, "revived": 0}

    with session_scope() as s:
        live = _live_hosts(s)
        hidden = _hidden_reasons(s)

    out: dict = {"marked": 0, "revived": 0, "dead": [], "unwatched_dead": {}}
    with session_scope() as s:
        for reason in hidden:
            host = reason.split(":", 1)[1]
            if resolves(host) is True:
                n = _revive(s, reason)
                out["revived"] += n
                log.warning("hoster-dns: %s znowu ma adres, przywrocono %d zrodel", host, n)
        for host in sorted(WATCHED):
            if live.get(host) and is_dead(host):
                n = _mark(s, host)
                out["marked"] += n
                out["dead"].append(host)
                if n:
                    log.warning("hoster-dns: %s bez adresu w DNS, ukryto %d zrodel", host, n)

    others = [h for h, n in live.items() if n >= _REPORT_MIN and h not in WATCHED]
    with ThreadPoolExecutor(max_workers=8) as ex:
        first = dict(zip(others, ex.map(resolves, others)))
    for host in [h for h, ok in first.items() if ok is False]:
        if is_dead(host):
            out["unwatched_dead"][host] = live[host]
    if out["unwatched_dead"]:
        log.warning(
            "hoster-dns: domeny bez adresu w DNS, nie chowane (brak na liscie WATCHED): %s",
            ", ".join(f"{h} ({n})" for h, n in sorted(out["unwatched_dead"].items())),
        )
    return out
