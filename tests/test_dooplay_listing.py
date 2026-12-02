from app.connectors.dooplay import _LIST_ITEM_RE


def _urls(html):
    return [m.group("url") or m.group("url2") for m in _LIST_ITEM_RE.finditer(html)]


def test_mangoporn_class_before_href():
    # mangoporn od 2026-10: klasa przed href, wczesniej wzorzec nie lapal nic.
    html = (
        '<a class="thumb" href="https://mangoporn.net/movies/major-creampie/"><div></div></a>'
        '<a class="infos" href="https://mangoporn.net/movies/major-creampie/" title="Major Creampie">'
        '<a title="Porn Movies" href="https://mangoporn.net/movies/category/porn-movies-xxx/" class="nav-link">'
    )
    assert _urls(html) == [
        "https://mangoporn.net/movies/major-creampie/",
        "https://mangoporn.net/movies/major-creampie/",
    ]


def test_old_layouts_still_match():
    assert _urls('<a href="https://mangoporn.net/movies/old-one/">x</a>') == ["https://mangoporn.net/movies/old-one/"]
    assert _urls('<a href="https://streamporn.li/watch-xxx-a/" class="ml-mask jt">') == ["https://streamporn.li/watch-xxx-a/"]
