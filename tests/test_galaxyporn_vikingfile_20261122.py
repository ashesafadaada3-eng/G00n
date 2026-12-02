"""galaxyporn 22.11.2026: nowa domena vikingfile i wpisy bez odtwarzacza."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from app.extractors._models import HosterDead
from app.extractors.tubes import galaxyporn as g


def _page(body: str, published: date | None) -> str:
    ld = (
        f'<script type="application/ld+json">{{"datePublished":"{published.isoformat()}T10:00:00+03:00"}}</script>'
        if published
        else ""
    )
    chat = '<iframe src="https://www5.cbox.ws/box/?boxid=937307&boxtag=4415cw"></iframe>'
    return f'<html><h1 class="entry-title">Tytul</h1>{body}{chat}{ld}</html>'


@pytest.mark.parametrize(
    "host",
    ["vikingfile.com", "vik1ngfile.site", "vik1ngf1le.online", "v1kingfile.xyz"],
)
def test_vikingfile_domains(host):
    url = f"https://{host}/f/9ST7UbrNSn"
    assert g._VIKINGFILE_RE.search(f'<a href="{url}">')
    assert g._NEEDS_WEBVIEW_RE.search(url)


def test_old_post_without_player_is_dead():
    old = date.today() - timedelta(days=400)
    assert g._no_player(_page("", old))


def test_fresh_post_without_player_is_not_dead():
    fresh = date.today() - timedelta(days=5)
    assert not g._no_player(_page("", fresh))


def test_post_without_date_is_not_dead():
    assert not g._no_player(_page("", None))


def test_post_with_player_or_link_is_not_dead():
    old = date.today() - timedelta(days=400)
    assert not g._no_player(_page('<iframe src="https://vikingfile.com/f/abc"></iframe>', old))
    assert not g._no_player(_page('<iframe src="https://vidara.to/e/qJ9Yxh0fqPyM"></iframe>', old))
    assert not g._no_player(_page('<a href="https://vik1ngf1le.online/f/abc">dl</a>', old))


def test_extract_raises_dead(monkeypatch):
    old = date.today() - timedelta(days=400)
    monkeypatch.setattr(g, "fetch_tube_html", lambda url, timeout=60.0: _page("", old))
    with pytest.raises(HosterDead):
        g.extract("https://galaxyporn.net/x/")
