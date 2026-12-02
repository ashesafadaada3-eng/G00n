"""Zgloszenia 2026-11-13."""
from __future__ import annotations

from app.connectors.base import RawMovie
from app.normalize.movies import normalize_movie
from app.resolve import movie_resolver

_PANDA = "https://i0.wp.com/pandanetwork.club/movies/wp-content/uploads/2026/11/09/09/1946429.jpg"
_AE = "https://imgs1cdn.adultempire.com/products/29/1946429h.jpg"


def test_poster_rewrite_keeps_source_as_fallback():
    norm = normalize_movie(RawMovie(external_id="nebenan-28", title="Nebenan! 28", poster_url=_PANDA))
    assert norm.poster_url == _AE
    assert norm.poster_fallback_url == _PANDA
    plain = normalize_movie(
        RawMovie(external_id="x", title="X", poster_url="https://example.test/cover.jpg")
    )
    assert plain.poster_fallback_url is None


def test_missing_ae_image_keeps_source_poster(monkeypatch):
    # e62bcc6b: AE nie ma obrazka dla czesci numerow, film zostawal bez okladki.
    norm = normalize_movie(RawMovie(external_id="nebenan-28", title="Nebenan! 28", poster_url=_PANDA))
    monkeypatch.setattr(movie_resolver, "_ae_image_exists", lambda url: False)
    assert movie_resolver._poster_for(norm) == _PANDA
    monkeypatch.setattr(movie_resolver, "_ae_image_exists", lambda url: True)
    assert movie_resolver._poster_for(norm) == _AE
    calls = []
    monkeypatch.setattr(movie_resolver, "_ae_image_exists", lambda url: calls.append(url))
    plain = normalize_movie(
        RawMovie(external_id="x", title="X", poster_url="https://example.test/cover.jpg")
    )
    assert movie_resolver._poster_for(plain) == "https://example.test/cover.jpg" and not calls


def test_galaxyporn_scene_carries_phash(monkeypatch):
    # 8d69480f: galaxyporn bez odcisku i bez dlugosci zostawal osobno mimo tej samej okladki.
    from app.connectors.base import RawFingerprint
    from app.connectors.direct_scrapers import galaxyporn as gp

    seen = []

    def fake_phash(url, *, referer):
        seen.append((url, referer))
        return [RawFingerprint(kind="phash", value="867a785ee9173231")]

    monkeypatch.setattr(gp, "phash_fingerprints", fake_phash)
    html = (
        '<h1 class="entry-title">Lilith Grace, Luxe La Fox - Smash That Like Button</h1>'
        '<div id="video-actors"><a href="/actor/lilith-grace/">Lilith Grace</a></div>'
        '<meta property="og:image" content="https://i.ibb.co/5hbZ7Xv1/medj-v2-100kb.jpg">'
    )
    scene = gp.GalaxyPornScraper()._parse_detail("https://galaxyporn.net/x/", html)
    assert [f.value for f in scene.fingerprints] == ["867a785ee9173231"]
    assert seen == [("https://i.ibb.co/5hbZ7Xv1/medj-v2-100kb.jpg", "https://galaxyporn.net/")]


def test_same_catalog_check_uses_tube_prefix():
    # Wszystkie tuby maja jedno zrodlo tube-scraper: bez prefiksu kazda scena z innej tuby
    # odpadala z dopasowania po phash (8d69480f).
    import uuid
    from types import SimpleNamespace

    from app.resolve import scene_resolver as sr

    seen = []

    class FakeSession:
        def execute(self, q):
            seen.append(q.compile())
            return SimpleNamespace(first=lambda: None)

    sr._has_ref_from_source(FakeSession(), uuid.uuid4(), uuid.uuid4(), "galaxyporncom:https://x/")
    assert "LIKE" in str(seen[0]) and "galaxyporncom:" in seen[0].params.values()
    sr._has_ref_from_source(FakeSession(), uuid.uuid4(), uuid.uuid4(), "8b1f2c3d-uuid-bez-prefiksu")
    assert "LIKE" not in str(seen[1])


def test_phash_dedup_plans_pairs_without_duration():
    # 8d69480f: phash_dedup bral tylko pary z dlugoscia (od 5 min, co do 3 s), wiec kopie bez
    # dlugosci (xmoviesforyou, galaxyporn) zostawaly osobno mimo identycznej okladki.
    import uuid
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from app.scheduler import phash_dedup as pd

    a, b, c = (str(uuid.uuid4()) for _ in range(3))
    when = datetime(2026, 11, 1, tzinfo=timezone.utc)
    seen = []

    class FakeResult(list):
        def all(self):
            return list(self)

    class FakeSession:
        def execute(self, stmt, params):
            sql = str(stmt)
            seen.append((sql, params))
            if "f2.value = r.value" in sql:
                return FakeResult([(a, b, 0, None), (a, c, 0, None)])
            if "bit_count" in sql:
                return FakeResult([])
            def side(i, title, canon=False):
                return SimpleNamespace(id=i, title_normalized=title, has_studio=False,
                                       created_at=when, canon=canon, live=1)
            return FakeResult([side(a, "smash that like button part 2"),
                               side(b, "smash that like button part 2", canon=True),
                               side(c, "smash that like button part 4")])

    plan = pd.plan_pairs(FakeSession(), days=21)
    assert [(k.id, d.id) for k, d in plan] == [(b, a)]  # kanon zostaje, part 4 odpada
    window = seen[0][1]
    assert window["bstart"] > window["start"] and seen[1][1].keys() >= {"start", "end", "bstart"}
