"""multporn.net (Drupal, 1.12.2026): zachodnie komiksy po angielsku, ok. 7 tys.

Dziala wprost z VPS, obrazki telefon pobiera sam (bez Referera i bez odcisku przegladarki).
  - lista najnowszych: /new?type=1&language=1&page=N (od 0, 15 na strone). type=1 to komiksy,
    type=3 to hentai manga, ktorej nie bierzemy: tytuly mowia o dzieciach ("little brat"),
    a tagi manga tego nie oznaczaja;
  - strona komiksu: tytul w <h1>, pola Drupala (field-author, field-com-group = Section,
    field-characters, field-category = Tags, field-user-tags), data w dcterms.date, wszystkie
    strony w bloku <noscript> galerii juicebox (styl juicebox_medium, ok. 720 px szerokosci);
  - seria: kazda czesc to osobny wezel z linkami "Previous:" / "Next:" (section-switcher).
    Czesci skladamy w jeden komiks z rozdzialami, tak jak trzymaja je allporncomic i novelcrow
    ("Mother Nikola 1-4" = "Mother Nikola [Kinkymation]" z czterema rozdzialami), inaczej
    kazda czesc bylaby osobnym dublem.

Zamiast tagu loli multporn ma kategorie "Mini Girl" i "Mini Male" oraz tagi uzytkownikow
("Young", "Elementary school"); blokuje je app/comics/resolver.py. Tagi uzytkownikow nie
ida do bazy (sporo smieci: "Sussy baka", "Good Art"), sprawdza je tylko blokada.
"""
from __future__ import annotations

import html as html_lib
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date

from app.comics.madara import ComicGone, fetch
from app.comics.parsed import ParsedChapter, ParsedComic
from app.normalize.text import normalize

ORIGIN = "multporn"
BASE = "https://multporn.net"

# Sekcje, ktore nie sa parodia: grupy porzadkowe strony.
_SECTION_SKIP = frozenset({"others", "crossovers", "mini comics", "ongoing"})
_SECTION_GENRE = frozenset({"furry"})
_MAX_PARTS = 300


@dataclass
class Node:
    """Jedna czesc (wezel Drupala) ze strony multporn."""
    url: str
    title: str
    node_id: str | None = None
    artists: list[str] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)
    characters: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    user_tags: list[str] = field(default_factory=list)
    released_at: date | None = None
    pages: list[str] = field(default_factory=list)
    cover_url: str | None = None
    prev_url: str | None = None
    next_url: str | None = None


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_FIELD_RE = re.compile(
    r'<div class="field field-name-(field-[\w-]+)[^"]*"><h3 class="field-label">[^<]*</h3>(.*?)</div>', re.S
)
_LINK_TEXT_RE = re.compile(r"<a[^>]*>(.*?)</a>", re.S)
_FIELD_ATTR = {
    "field-author": "artists",
    "field-com-group": "sections",
    "field-characters": "characters",
    "field-category": "tags",
    "field-user-tags": "user_tags",
}


def _text(fragment: str) -> str:
    return _WS_RE.sub(" ", html_lib.unescape(_TAG_RE.sub(" ", fragment))).strip()


def absolute(href: str) -> str:
    """Adres wezla bez zapytania ("?r=1" w czesci linkow) i z domena."""
    href = html_lib.unescape(href).split("?", 1)[0].split("#", 1)[0]
    return href if href.startswith("http") else BASE + href


def cover_from_og(og: str | None) -> str | None:
    """Okladka w rozmiarze kafelka listy (styl search_comics, ok. 390x560, 90 KB) zamiast
    1500 px z og:image. Plik stylu juz istnieje (strona pokazuje go na liscie), wiec dziala bez
    tokenu itok."""
    if not og:
        return None
    return re.sub(r"/styles/[^/]+/public/", "/styles/search_comics/public/", html_lib.unescape(og)).split("?", 1)[0]


def parse_node(url: str, page_html: str) -> Node:
    title_m = re.search(r"<h1[^>]*>(.*?)</h1>", page_html, re.S)
    node = Node(url=url, title=_text(title_m.group(1)) if title_m else "")
    id_m = re.search(r'<article id="node-(\d+)"', page_html)
    node.node_id = id_m.group(1) if id_m else None
    for m in _FIELD_RE.finditer(page_html):
        attr = _FIELD_ATTR.get(m.group(1))
        if attr is None:
            continue
        names = [_text(a) for a in _LINK_TEXT_RE.findall(m.group(2))]
        target = getattr(node, attr)
        target += [n for n in names if n and n not in target]
    date_m = re.search(r'name="dcterms\.date" content="(\d{4}-\d{2}-\d{2})', page_html)
    if date_m:
        node.released_at = date.fromisoformat(date_m.group(1))
    box = re.search(r'class="juicebox-container">\s*<noscript>(.*?)</noscript>', page_html, re.S)
    if box:
        for src in re.findall(r'<img[^>]+src="([^"]+)"', box.group(1)):
            src = html_lib.unescape(src).strip()
            if src.startswith("http") and src not in node.pages:
                node.pages.append(src)
    og = re.search(r'property="og:image" content="([^"]+)"', page_html)
    node.cover_url = cover_from_og(og.group(1) if og else None) or (node.pages[0] if node.pages else None)
    for href, side in re.findall(r'<a href="([^"]+)" class="section-switcher-([lr])"', page_html):
        if side == "l":
            node.prev_url = absolute(href)
        else:
            node.next_url = absolute(href)
    return node


def parse_listing(page_html: str) -> list[str]:
    out: list[str] = []
    for href in re.findall(r'views-field-title">\s*<strong[^>]*>\s*<a href="(/comics/[^"]+)"', page_html):
        url = absolute(href)
        if url not in out:
            out.append(url)
    return out


# Wezly z biezacego przebiegu: czesci jednej serii sa na liscie obok siebie, a kazda prowadzi
# do calej serii. Krotki czas zycia, zeby nastepny przebieg widzial nowe linki "Next".
_NODE_TTL_SEC = 1800
_cache: dict[str, tuple[float, Node]] = {}
_cache_lock = threading.Lock()


def node(url: str) -> Node:
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(url)
    if hit and now - hit[0] < _NODE_TTL_SEC:
        return hit[1]
    parsed = parse_node(url, fetch(url))
    with _cache_lock:
        if len(_cache) > 20_000:
            _cache.clear()
        _cache[url] = (now, parsed)
    return parsed


def series(url: str) -> list[Node]:
    """Wszystkie czesci serii, od pierwszej. Wezel bez linkow to seria z jednej czesci."""
    start = node(url)
    root, seen = start, {start.url}
    while root.prev_url and root.prev_url not in seen and len(seen) < _MAX_PARTS:
        seen.add(root.prev_url)
        try:
            root = node(root.prev_url)
        except ComicGone:
            break
    parts, seen = [root], {root.url}
    while parts[-1].next_url and parts[-1].next_url not in seen and len(parts) < _MAX_PARTS:
        seen.add(parts[-1].next_url)
        try:
            parts.append(node(parts[-1].next_url))
        except ComicGone:
            break
    # Linki niespojne (wczesniejsza czesc wskazuje dalej inny wezel): czesc osobno.
    return parts if start.url in seen else [start]


_PART_WORDS = frozenset({"part", "pt", "vol", "volume", "chapter", "ch", "issue", "episode", "ep", "book", "no"})
_TRAILING_NUMBER_RE = re.compile(
    r"[\s:#.,-]*(?:part|pt|vol(?:ume)?|chapter|ch|issue|episode|ep|book)?\.?\s*#?\d+\s*$", re.I
)


def series_title(titles: list[str]) -> str:
    """Wspolny poczatek tytulow czesci: "Mother Nikola 1".."4" -> "Mother Nikola",
    "Air Nation Today Vol 1", "Vol 2" -> "Air Nation Today"."""
    first = titles[0]
    if len(titles) < 2:
        return first
    common: list[str] = []
    for words in zip(*(t.split() for t in titles), strict=False):
        if all(normalize(w) == normalize(words[0]) for w in words):
            common.append(words[0])
        else:
            break
    while common and (not normalize(common[-1]) or normalize(common[-1]) in _PART_WORDS):
        common.pop()
    title = " ".join(common).rstrip(" :#.,-")
    if len(normalize(title)) >= 3:
        return title
    return _TRAILING_NUMBER_RE.sub("", first).strip() or first


def to_comic(parts: list[Node]) -> ParsedComic:
    root = parts[0]
    pc = ParsedComic(
        origin=ORIGIN, url=root.url, title=series_title([p.title for p in parts]),
        external_id=root.node_id, cover_url=root.cover_url, kind="Western",
    )

    def add(target: list[str], names: list[str]) -> None:
        target += [n for n in names if n not in target]

    for p in parts:
        add(pc.artists, p.artists)
        add(pc.characters, p.characters)
        add(pc.genres, p.tags)
        add(pc.check_only_tags, p.user_tags)
        for section in p.sections:
            key = section.lower()
            if key == "ongoing":
                pc.status = "OnGoing"
            elif key in _SECTION_GENRE:
                add(pc.genres, [section])
            elif key not in _SECTION_SKIP:
                add(pc.parodies, [section])
    pc.chapters = [
        ParsedChapter(url=p.url, title=p.title or None, position=i, released_at=p.released_at,
                      page_urls=p.pages or None)
        for i, p in enumerate(parts)
    ]
    return pc


@dataclass(frozen=True)
class MultpornSite:
    origin: str = ORIGIN

    def listing_urls(self, page: int) -> list[str]:
        return parse_listing(fetch(f"{BASE}/new?type=1&language=1&page={page - 1}"))

    def fetch_comic(self, url: str) -> ParsedComic:
        return to_comic(series(url))

    def fetch_chapter_pages(self, url: str) -> list[str]:
        return parse_node(url, fetch(url)).pages

    def owns(self, url: str) -> bool:
        return url.startswith(BASE + "/")


SITE = MultpornSite()
