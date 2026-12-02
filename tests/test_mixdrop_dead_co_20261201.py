"""xmoviesforyou: przyciski na martwy mixdrop.co ida na mixdrop.ag (1.12.2026)."""
from __future__ import annotations


def test_embed_iframe_rewrites_dead_mixdrop_co(monkeypatch):
    from app.extractors.tubes import _embed_iframe as ei

    page = (
        '<html><p>Watch:<br /><a href="https://mixdrop.co/f/o71l0wlqiljj3zl" target="_blank">'
        "<span>MIXDROP</span></a></p></html>"
    )
    seen: list[str] = []

    def fake_hoster(url, *a, **k):
        seen.append(url)
        return None

    monkeypatch.setattr(ei, "extract_stream_from_hoster", fake_hoster, raising=False)
    out = ei.extract("https://xmoviesforyou.com/analonly-kendra-cole-hard-anal-for-kendra", page_html=page) or []
    links = [s.link for s in out] + seen
    assert any("mixdrop.ag/e/o71l0wlqiljj3zl" in u for u in links)
    assert not any("mixdrop.co/" in u for u in links)


def test_other_mixdrop_domains_untouched():
    from app.extractors.tubes import _embed_iframe as ei

    assert ei._MIXDROP_DEAD_HOST_RE.sub(r"\1mixdrop.ag/", "https://miiixdrop.co/e/a") == "https://miiixdrop.co/e/a"
    assert ei._MIXDROP_DEAD_HOST_RE.sub(r"\1mixdrop.ag/", "https://mixdrop.com/e/a") == "https://mixdrop.com/e/a"
    assert ei._MIXDROP_DEAD_HOST_RE.sub(r"\1mixdrop.ag/", "https://www.mixdrop.co/e/a") == "https://mixdrop.ag/e/a"
