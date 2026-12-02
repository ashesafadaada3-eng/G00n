"""Przycinanie ogona tagow z rule34video (tagowanie w stylu booru).

Skad problem: rule34video taguje jak booru, czyli nazwami postaci, serii i autorow.
Zmierzone 2026-08-14: **356 scen ma 1112 roznych tagow**, srednio 13,5 na scene, rekord
161 (zgloszenie uzytkownika o scenie "TEMPTATION - Episode 14"). Z tych 1112 tagow
**602 wystepuja dokladnie raz**, a 763 najwyzej dwa razy. To sa nazwy wlasne.

Same w sobie nie sa bledne, ludzie ich szukaja, ale 356 scen wrzuca ponad tysiac pozycji
do WSPOLNEJ listy tagow, ktorej uzywa caly katalog (1,9 mln scen). Stad przyciecie,
a nie skasowanie zrodla.

Dwie reguly, obie potrzebne (zmierzone osobno):
  1. **Prog czestosci**: tag musi wystepowac na >=3 scenach rule34video. Sam prog zbija
     srednia 13,5 -> 10,9 i rekord 161 -> 104, wiec NIE wystarcza.
  2. **Limit na scene**: najwyzej 15 tagow, zostawiamy najczestsze w obrebie serwisu.
     Dopiero to domyka rekord.

Ochrona tagow wspolnych dotyczy TYLKO progu, nie limitu, i to jest istotne. Tag uzywany
takze poza rule34video (np. "Bondage") nalezy do wspolnego slownika, wiec nie kasujemy go
z powodu niskiej czestosci w obrebie serwisu. Ale limit na scene obejmuje go normalnie:
scena nie powinna miec 161 tagow niezaleznie od tego, czyje one sa.

Pierwsza wersja tej reguly wylaczala tagi wspolne takze z limitu i przez to prawie nie
dzialala: rekord spadal 161 -> 147 zamiast do 15, bo najbardziej obsypana scena skladala
sie glownie z tagow wspolnych.

Uwaga o zbieznosci: limit na scene obniza liczniki tagow, wiec kolejny przebieg moze
zejsc nieco nizej, zanim sie ustabilizuje. Liczniki bierzemy ze SNAPSHOTU sprzed zmian
w danym przebiegu, zeby jeden przebieg nie kaskadowal sam na sobie.
"""
from __future__ import annotations

import logging

from sqlalchemy import text

from app.db import session_scope

log = logging.getLogger(__name__)

ORIGIN = "tube:rule34video"
MIN_SCENES_PER_TAG = 3
MAX_TAGS_PER_SCENE = 15

_SQL = text(
    """
WITH r34 AS (
    SELECT DISTINCT p.scene_id AS id
    FROM playback_sources p
    WHERE p.origin = :origin
),
-- snapshot licznikow SPRZED zmian w tym przebiegu
freq AS (
    SELECT st.tag_id, count(*) AS c
    FROM scene_tags st JOIN r34 ON r34.id = st.scene_id
    GROUP BY st.tag_id
),
-- tag uzywany takze poza rule34video nalezy do wspolnego slownika, nie ruszamy
shared AS (
    SELECT DISTINCT st.tag_id
    FROM scene_tags st
    WHERE st.tag_id IN (SELECT tag_id FROM freq)
      AND st.scene_id NOT IN (SELECT id FROM r34)
),
ranked AS (
    SELECT st.scene_id, st.tag_id, f.c AS cnt,
           (st.tag_id IN (SELECT tag_id FROM shared)) AS is_shared,
           row_number() OVER (PARTITION BY st.scene_id ORDER BY f.c DESC, st.tag_id) AS rn
    FROM scene_tags st
    JOIN r34 ON r34.id = st.scene_id
    JOIN freq f ON f.tag_id = st.tag_id
),
doomed AS (
    SELECT scene_id, tag_id FROM ranked
    -- limit obowiazuje wszystkie tagi; prog tylko te wylacznie rule34video
    WHERE rn > :max_tags OR (cnt < :min_scenes AND NOT is_shared)
)
DELETE FROM scene_tags st
USING doomed d
WHERE st.scene_id = d.scene_id AND st.tag_id = d.tag_id
"""
)

# Tagi, ktore po przycieciu nie wisza juz nigdzie. Zostawione zasmiecalyby liste tagow
# mimo zerowej liczby scen.
_SQL_ORPHANS = text(
    """
DELETE FROM tags t
WHERE NOT EXISTS (SELECT 1 FROM scene_tags st WHERE st.tag_id = t.id)
  AND NOT EXISTS (SELECT 1 FROM movie_tags mt WHERE mt.tag_id = t.id)
  AND NOT EXISTS (SELECT 1 FROM blacklisted_tags bt WHERE bt.tag_id = t.id)
"""
)


def run() -> dict[str, int]:
    """Przytnij ogon i skasuj osierocone tagi. Zwraca licznik zmian."""
    with session_scope() as session:
        removed = session.execute(
            _SQL,
            {
                "origin": ORIGIN,
                "min_scenes": MIN_SCENES_PER_TAG,
                "max_tags": MAX_TAGS_PER_SCENE,
            },
        ).rowcount
        orphans = session.execute(_SQL_ORPHANS).rowcount
        session.commit()
    log.info(
        "tag_tail_trim: usunieto %s przypisan, %s osieroconych tagow", removed, orphans
    )
    return {"removed": removed or 0, "orphans": orphans or 0}
