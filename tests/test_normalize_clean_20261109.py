"""Przeglad 2026-11-09, etap 1: normalize jako jedno miejsce czyszczenia tekstu i adresow."""
from __future__ import annotations

from app.connectors.base import RawPerformer, RawPlaybackSource, RawScene, RawStudio, RawTag
from app.normalize.images import normalize_image_url
from app.normalize.scenes import normalize_scene
from app.normalize.text import clean_text, fix_mojibake


def test_fix_mojibake_real_eporner_titles():
    assert fix_mojibake("18 AÃ±os") == "18 Años"
    assert fix_mojibake("Kitana Let\u00e2\u0080\u0099s Her Tinder Date") == "Kitana Let\u2019s Her Tinder Date"
    assert fix_mojibake("PAMELA SAGAZ QUASE N\u00c3\u0083O AGUENTEI") == "PAMELA SAGAZ QUASE NÃO AGUENTEI"
    # Prawdziwe akcenty i zwykly tekst zostaja.
    assert fix_mojibake("Liebling Der Schwiegermütter (1979)") == "Liebling Der Schwiegermütter (1979)"
    assert fix_mojibake("Plain title") == "Plain title"


def test_clean_text_entities_zero_width_nul():
    assert clean_text("Molly O&#039;Connor") == "Molly O'Connor"
    assert clean_text("AIt Girl Pleases \u00e2\u0080\u008bherself") == "AIt Girl Pleases herself"
    assert clean_text("a\x00b") == "ab"
    assert clean_text(None) == ""


def test_normalize_image_url():
    assert normalize_image_url("//ptx.cdntrex.com/a.jpg") == "https://ptx.cdntrex.com/a.jpg"
    assert normalize_image_url("https:https://cdn.x/a.jpg") == "https://cdn.x/a.jpg"
    assert normalize_image_url("https://x/a.jpg?w=1&amp;h=2") == "https://x/a.jpg?w=1&h=2"
    assert normalize_image_url(r"https:\/\/x\/a.jpg") == "https://x/a.jpg"
    assert normalize_image_url("/thumbs/1.jpg", base="https://tube.x/video/1") == "https://tube.x/thumbs/1.jpg"
    assert normalize_image_url("/thumbs/1.jpg") is None
    assert normalize_image_url("data:image/png;base64,AAA", base="https://x/") is None
    assert normalize_image_url("  ") is None


def test_normalize_scene_applies_everything():
    raw = RawScene(
        external_id="t:1", title="18 AÃ±os &amp; more", duration_sec=99999, url="https://x/1",
        performers=[RawPerformer(name="Molly O&#039;Connor")],
        studio=RawStudio(name="Bad&#039;s Studio"), tags=[RawTag(name="Big &amp; Tall")],
        playback_sources=[RawPlaybackSource(origin="tube:x", page_url="https://tube.x/v/1", thumbnail_url="//cdn.x/t.jpg")],
    )
    n = normalize_scene(raw)
    assert n.title == "18 Años & more"
    assert n.duration_sec is None
    assert n.performers[0].canonical_name == "Molly O'Connor"
    assert n.studio.name == "Bad's Studio"
    assert n.tags[0].name == "Big & Tall"
    assert n.playback_sources[0].thumbnail_url == "https://cdn.x/t.jpg"
