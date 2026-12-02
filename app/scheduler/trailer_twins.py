"""Krotki skrot tej samej sceny scalany z pelna wersja.

Studia wrzucaja na tuby kilkuminutowe skroty swoich scen pod tym samym tytulem ("Hello Dolly!
The Best Of All Dolled Up" 7 min obok 50 min, zgloszenie 49d7fc85, 5.11.2026). Dedup ich nie
laczy, bo wymaga zgodnej dlugosci, wiec skrot wisial jako osobna scena. 12 355 takich scen.

Para: identyczny znormalizowany tytul od 5 slow (krotsze to czesto same nazwiska, "paris
lincoln", pod ktorymi siedza rozne filmy), wspolna osoba, skrot ponizej 15 min i co najmniej
dwa razy krotszy, a pelna wersja ma zywe zrodlo. Zrodla skrotu dostaja dead_at (zostaja w
historii, apka ich nie proponuje), potem scena idzie do pelnej. Decyzja Jana 5.11.2026.
"""
from __future__ import annotations

import logging
import uuid as _u

from sqlalchemy import text

from app.db import session_scope
from app.resolve.scene_merge import merge_scenes

log = logging.getLogger(__name__)

DEAD_REASON = "skrot pelnej sceny"
_MAX_SHORT_SEC = 899
_MIN_LONG_SEC = 900
_MIN_WORDS = 5

_PAIRS_SQL = """
SELECT DISTINCT ON (a.id) a.id AS short_id, b.id AS long_id
FROM scenes a
JOIN scenes b ON b.title_normalized = a.title_normalized AND b.id <> a.id
             AND b.duration_sec >= 2 * a.duration_sec AND b.duration_sec >= :min_long
WHERE a.duration_sec BETWEEN 60 AND :max_short
  AND ({window})
  AND array_length(regexp_split_to_array(a.title_normalized, ' '), 1) >= :min_words
  AND EXISTS (SELECT 1 FROM scene_performers x JOIN scene_performers y
              ON y.performer_id = x.performer_id AND y.scene_id = b.id WHERE x.scene_id = a.id)
  AND EXISTS (SELECT 1 FROM playback_sources p WHERE p.scene_id = b.id AND p.dead_at IS NULL)
  AND NOT EXISTS (SELECT 1 FROM scene_external_refs r JOIN sources so ON so.id = r.source_id
                  WHERE r.scene_id = a.id AND so.kind IN ('tpdb', 'stashdb'))
ORDER BY a.id,
  (SELECT count(*) FROM playback_sources p WHERE p.scene_id = b.id AND p.dead_at IS NULL) DESC,
  b.created_at
"""


def plan_twins(session, *, days: int | None) -> list[tuple[str, str]]:
    """[(skrot, pelna)]. `days=None` = caly katalog; inaczej skrot albo pelna swieza."""
    window = (
        "true" if days is None else
        "a.created_at > now() - make_interval(days => :days) "
        "OR b.created_at > now() - make_interval(days => :days)"
    )
    rows = session.execute(
        text(_PAIRS_SQL.format(window=window)),
        {"days": days, "min_long": _MIN_LONG_SEC, "max_short": _MAX_SHORT_SEC, "min_words": _MIN_WORDS},
    ).all()
    return [(str(a), str(b)) for a, b in rows]


def run_trailer_twins(*, days: int | None = 21, commit: bool = True) -> dict[str, int]:
    with session_scope() as s:
        plan = plan_twins(s, days=days)
    merged = errors = 0
    if commit:
        gone: set[str] = set()
        for short_id, long_id in plan:
            # Pelna wersja moze byc czyims skrotem albo zniknac w tym samym przebiegu.
            if short_id in gone or long_id in gone:
                continue
            try:
                with session_scope() as s:
                    s.execute(
                        text("UPDATE playback_sources SET dead_at = now(), dead_reason = :r "
                             "WHERE scene_id = :i AND dead_at IS NULL"),
                        {"r": DEAD_REASON, "i": _u.UUID(short_id)},
                    )
                    merge_scenes(s, keep_id=_u.UUID(long_id), drop_id=_u.UUID(short_id), resolved_by="trailer_twin")
                gone.add(short_id)
                merged += 1
            except Exception as e:  # pragma: no cover - obronnie
                errors += 1
                if errors <= 20:
                    log.warning("trailer_twins %s -> %s: %s", short_id[:8], long_id[:8], str(e)[:120])
    result = {"pairs": len(plan), "merged": merged, "errors": errors}
    log.info("trailer_twins: %s", result)
    return result
