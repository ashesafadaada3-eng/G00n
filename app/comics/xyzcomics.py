"""xyzcomics.com (WordPress, 1.12.2026): zachodnie komiksy i komiksy 3D, ok. 27 tys. wpisow.

Cloudflare odrzuca VPS (403), wiec wszystko idzie przez page_get, ktore samo przechodzi na
proxy. Obrazki telefon pobiera wprost (OkHttp dostaje 200). REST /wp-json/wp/v2/posts daje
wpis razem z trescia (wszystkie strony w galerii), wiec strony rozdzialu zapisuje juz import.

Kazdy wpis to jedna czesc, bez taksonomii serii i zwykle bez pola artysty: artysta siedzi w
tytule w kilku ukladach ("Artysta - Tytul" z polpauza, "[Artysta] Tytul", "Tytul [Artysta]",
"Tytul by Artysta") i w tagach albo kategoriach studiow (CRAZYDAD 3D, PigKing). Serie
skladamy po (artysta, tytul bez numeru czesci), szukajac pozostalych czesci wyszukiwarka
REST po tytule. Strona wrzuca tez stare komiksy z nowa data (obrazki z folderu 2012/05 we
wpisie z 30.11.2026), wiec data rozdzialu to miesiac wgrania obrazkow, gdy jest duzo starszy.

Kategoria Hentai Comics pominieta (doujiny slabo tagowane pod nieletnich), tak jak manga z
multporn. Wersje jezykowe ("(Spanish)", "[French]") tez pomijamy.
"""
from __future__ import annotations

import html as html_lib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date
from urllib.parse import quote

from app.comics.madara import ComicGone, fetch
from app.comics.parsed import ParsedChapter, ParsedComic
from app.normalize.text import normalize

log = logging.getLogger(__name__)

ORIGIN = "xyzcomics"
BASE = "https://xyzcomics.com"
API = BASE + "/wp-json/wp/v2"
_POST_FIELDS = "id,date,link,title,categories,tags,wp-manga-artists,content"
PER_PAGE = 50

# Kategorie, ktore mowia o rodzaju; pozostale (CRAZYDAD 3D, PigKing, Milftoon...) to studia.
_KIND_CATEGORIES = {
    "porn comics": "Western", "3d comics": "3D", "furry comics": "Western", "ai porn": "Ai Generated",
    "black n white": "Western", "cartoon": "Western", "incest comics": "Western",
    "indian porn comics": "Indian", "interracial comics": "Western", "mind control": "Western",
    "the simpsons": "Western", "hentai comics": "Hentai",
}
_SKIP_KINDS = frozenset({"Hentai"})
_LANGUAGE_RE = re.compile(
    r"[(\[]\s*(?:spanish|espa[nñ]ol|portugu[eê]s|portuguese|french|fran[cç]ais|german|deutsch|italian|"
    r"italiano|russian|chinese|japanese|polish|dutch|korean)\s*[)\]]", re.I,
)
# Tag z serwisu idzie do bazy, gdy jest w co najmniej tylu wpisach (bez jednorazowych
# artystow i literowek typu "blojob").
_MIN_TAG_COUNT = 20


def _get_json(url: str):
    return json.loads(fetch(url, timeout=60))


def key(name: str) -> str:
    """Porownanie nazw artystow niezaleznie od spacji: "CRAZYDAD 3D" = "CrazyDad3D"."""
    return normalize(name).replace(" ", "")


@dataclass
class Post:
    id: int
    url: str
    title: str
    posted_at: date | None
    categories: list[str] = field(default_factory=list)
    tags: list[tuple[str, int]] = field(default_factory=list)  # (nazwa, liczba wpisow)
    artist_terms: list[str] = field(default_factory=list)
    pages: list[str] = field(default_factory=list)
    thumb: str | None = None  # pierwsza strona jako miniatura WordPressa (240x360, ok. 15 KB)


# ---------------------------------------------------------------- nazwy terminow

_terms: dict[str, dict[int, tuple[str, int]]] = {"tags": {}, "categories": {}, "wp-manga-artists": {}}
_terms_lock = threading.Lock()


def _term_names(tax: str, ids: list[int]) -> list[tuple[str, int]]:
    known = _terms[tax]
    missing = [i for i in dict.fromkeys(ids) if i not in known]
    for start in range(0, len(missing), 100):
        chunk = missing[start:start + 100]
        rows = _get_json(f"{API}/{tax}?include={','.join(map(str, chunk))}&per_page=100&_fields=id,name,count")
        with _terms_lock:
            for r in rows:
                known[r["id"]] = (html_lib.unescape(r["name"]).strip(), int(r.get("count") or 0))
    return [known[i] for i in ids if i in known]


# ---------------------------------------------------------------- wpis

_SIZE_RE = re.compile(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp|gif)$)", re.I)


def content_images(content_html: str) -> list[str]:
    """Obrazki galerii w kolejnosci strony, tak jak sa (miniatury "-240x360")."""
    out: list[str] = []
    for src in re.findall(r'<img\b[^>]*?\ssrc="([^"]+)"', content_html):
        src = html_lib.unescape(src).strip().split("?", 1)[0]
        if "/wp-content/uploads/" in src and src not in out:
            out.append(src)
    return out


def parse_post(row: dict) -> Post:
    posted = row.get("date") or ""
    post = Post(
        id=int(row["id"]), url=row["link"], title=html_lib.unescape(row["title"]["rendered"]).strip(),
        posted_at=date.fromisoformat(posted[:10]) if len(posted) >= 10 else None,
    )
    post.categories = [n for n, _ in _term_names("categories", row.get("categories") or [])]
    post.tags = _term_names("tags", row.get("tags") or [])
    post.artist_terms = [n for n, _ in _term_names("wp-manga-artists", row.get("wp-manga-artists") or [])]
    images = content_images((row.get("content") or {}).get("rendered") or "")
    post.pages = list(dict.fromkeys(_SIZE_RE.sub("", src) for src in images))
    post.thumb = images[0] if images else None
    return post


def kind_of(post: Post) -> str:
    for c in post.categories:
        kind = _KIND_CATEGORIES.get(normalize(c))
        if kind:
            return kind
    return "Western"


def released_at(post: Post) -> date | None:
    """Data wpisu, chyba ze obrazki wgrano duzo wczesniej (stary komiks wrzucony ponownie)."""
    for url in post.pages[:1]:
        m = re.search(r"/uploads/(\d{4})/(\d{2})/", url)
        if m:
            uploaded = date(int(m.group(1)), int(m.group(2)), 1)
            if post.posted_at is None or (post.posted_at - uploaded).days > 62:
                return uploaded
    return post.posted_at


# ---------------------------------------------------------------- tytul: artysta i seria

_SEGMENT_RE = re.compile(r"\s+[\u2013\u2014]\s+|\s+-\s+|(?<=[\w)\]])[\u2013\u2014-]\s+")
_PART_RE = re.compile(
    r"[\s:#.,-]*(?:part|pt|parte|vol(?:ume)?|chapter|chap|ch|issue|episode|ep|book|no)?\.?\s*#?(\d+(?:\.\d+)?)\s*$", re.I
)


def _is_known(segment: str, known: set[str]) -> bool:
    """Segment tytulu to nazwa z tagow wpisu, takze skrocona: "ZZZ" = tag "ZZZ Comic",
    "Jmoz" = "JMoz Comix"."""
    k = key(segment)
    if len(k) < 3 or len(segment.split()) > 4:
        return False
    return k in known or any(len(k) >= 3 and other.startswith(k) and len(other) - len(k) <= 6 for other in known)


def split_artist(title: str, known: set[str], given: list[str],
                 artist_names: frozenset[str] = frozenset()) -> tuple[list[str], str]:
    """(artysci, tytul bez artysty). Segment tytulu jest artysta, gdy jest wsrod tagow, kategorii
    studiow i artystow wpisu (`known`, takze skrocony) albo dokladnie artysta znany z innych
    stron (`artist_names`: "Hermit Moth - College Drama", gdy wpis nie ma tagu artysty)."""
    artists = list(given)
    t = _LANGUAGE_RE.sub(" ", title).strip()
    m = re.match(r"^\[([^\]]{2,64})\]\s*(.+)$", t)
    if m:
        artists.append(m.group(1).strip())
        t = m.group(2).strip()
    # "Tytul [Artysta]" albo "Tytul [Artysta] (Parodia)"
    m = re.match(r"^(.+?)\s*\[([^\]]{2,64})\]\s*(\([^)]*\))?\s*$", t)
    if m:
        artists.append(m.group(2).strip())
        t = f"{m.group(1).strip()} {m.group(3) or ''}".strip()
    m = re.match(r"^(.+?)\s+\(?by\s+([^()]{2,64}?)\)?\s*$", t, re.I)
    if m:
        artists.append(m.group(2).split(",")[0].strip())
        t = m.group(1).strip()
    # "Artysta - Tytul": gdy artysta juz jest, segment musi byc nim samym, inaczej
    # "[Shiniez] Sunstone - Volume 8" zgubilby tytul serii (tag "Sunstone").
    def is_artist(segment: str) -> bool:
        k = key(segment)
        return k in have or (not have and _is_known(segment, known)) or (len(k) >= 4 and k in artist_names)

    have = {key(a) for a in artists}
    segs = [s.strip() for s in _SEGMENT_RE.split(t) if s.strip()]
    # Najwyzej dwa segmenty z przodu ("TSFSingularity - CunCyun - Deus Ex Makima"), jeden z tylu.
    n_segs = len(segs)
    for _ in range(2):
        if len(segs) > 1 and is_artist(segs[0]):
            artists.append(segs.pop(0))
            have.add(key(artists[-1]))
    if len(segs) > 1 and is_artist(segs[-1]):
        artists.append(segs.pop())
    if len(segs) < n_segs:
        t = " - ".join(segs)
    seen: set[str] = set()
    out = [a for a in artists if key(a) and not (key(a) in seen or seen.add(key(a)))]
    return out, t.strip(" -\u2013\u2014:")


def series_part(title: str) -> tuple[str, float | None]:
    """("Family Sins 27") -> ("Family Sins", 27). Bez numeru: (tytul, None)."""
    m = _PART_RE.search(title)
    if m and m.start() > 0:
        base = title[:m.start()].strip(" -\u2013\u2014:#.,")
        if len(normalize(base)) >= 3:
            return base, float(m.group(1))
    return title, None


@dataclass
class Part:
    post: Post
    artists: list[str]
    title: str  # tytul bez artysty
    base: str  # i bez numeru czesci
    number: float | None

    @property
    def series_key(self) -> tuple[str, str]:
        return (key(self.artists[0]) if self.artists else "", normalize(self.base))


_artists_cache: tuple[float, frozenset[str]] = (0.0, frozenset())


def db_artist_keys() -> frozenset[str]:
    """Klucze artystow z bazy (wszystkie strony), odswiezane co godzine."""
    global _artists_cache
    at, keys = _artists_cache
    if time.monotonic() - at < 3600:
        return keys
    try:
        from sqlalchemy import select

        from app.db import session_scope
        from app.models.comic import ComicArtist

        with session_scope() as db:
            keys = frozenset(n.replace(" ", "") for n in db.execute(select(ComicArtist.name_normalized)).scalars())
    except Exception as e:  # noqa: BLE001
        log.info("xyzcomics: artysci z bazy: %s", e)
    _artists_cache = (time.monotonic(), keys)
    return keys


def to_part(post: Post) -> Part:
    known = {key(n) for n, _ in post.tags} | {key(c) for c in post.categories} | {key(a) for a in post.artist_terms}
    known.discard("")
    db_artists = db_artist_keys()
    artists, title = split_artist(post.title, known, post.artist_terms, db_artists)
    # Tytul nie mowi nic o artyscie: tag, ktory jest artysta z innych stron, potem studio z kategorii.
    if not artists:
        artists = [n for n, _ in post.tags if len(key(n)) >= 5 and key(n) in db_artists][:1]
    if not artists:
        artists = [c for c in post.categories if normalize(c) not in _KIND_CATEGORIES][:1]
    base, number = series_part(title)
    return Part(post=post, artists=artists, title=title, base=base, number=number)


def build_comic(parts: list[Part]) -> ParsedComic | None:
    """Czesci jednej serii -> komiks. Ta sama czesc dwa razy: zostaje ta z wieksza liczba stron."""
    by_number: dict[float | None, Part] = {}
    loose: list[Part] = []
    for p in parts:
        if p.number is None:
            loose.append(p)
            continue
        prev = by_number.get(p.number)
        if prev is None or len(p.post.pages) > len(prev.post.pages):
            by_number[p.number] = p
    ordered = sorted(by_number.values(), key=lambda p: p.number) + sorted(loose, key=lambda p: p.post.id)
    ordered = [p for p in ordered if p.post.pages]
    if not ordered:
        return None
    first = ordered[0]
    # Pojedyncza czesc z numerem ("NerdHolic 7") szuka dubla tez po tytule serii: komiks z innej
    # strony moze ja miec jako rozdzial.
    single = len(ordered) == 1
    pc = ParsedComic(
        origin=ORIGIN, url=first.post.url, title=first.title if single else first.base,
        alt_title=first.base if single and first.number is not None else None,
        external_id=str(first.post.id), cover_url=first.post.thumb or first.post.pages[0],
        kind=kind_of(first.post),
    )
    for p in ordered:
        pc.artists += [a for a in p.artists if key(a) not in {key(x) for x in pc.artists}]
    artist_keys = {key(a) for a in pc.artists}
    for p in ordered:
        for name, count in p.post.tags:
            if key(name) in artist_keys:
                continue
            pc.check_only_tags.append(name)
            if count >= _MIN_TAG_COUNT and name not in pc.tags:
                pc.tags.append(name)
        if any(normalize(c) == "furry comics" for c in p.post.categories) and "Furry" not in pc.genres:
            pc.genres.append("Furry")
    pc.chapters = [
        ParsedChapter(url=p.post.url, title=p.post.title, position=i, released_at=released_at(p.post),
                      page_urls=p.post.pages)
        for i, p in enumerate(ordered)
    ]
    return pc


# ---------------------------------------------------------------- pobieranie

_POST_TTL_SEC = 1800
_posts: dict[str, tuple[float, Post]] = {}
_series: dict[tuple[str, str], tuple[float, list[Part]]] = {}
_cache_lock = threading.Lock()


def _remember(post: Post) -> None:
    with _cache_lock:
        if len(_posts) > 20_000:
            _posts.clear()
            _series.clear()
        _posts[post.url] = (time.monotonic(), post)


def _cached_post(url: str) -> Post | None:
    with _cache_lock:
        hit = _posts.get(url)
    return hit[1] if hit and time.monotonic() - hit[0] < _POST_TTL_SEC else None


def wanted(post: Post) -> bool:
    return kind_of(post) not in _SKIP_KINDS and not _LANGUAGE_RE.search(post.title)


def listing_posts(page: int, per_page: int = PER_PAGE) -> list[Post]:
    rows = _get_json(f"{API}/posts?per_page={per_page}&page={page}&orderby=date&order=desc&_fields={_POST_FIELDS}")
    posts = [parse_post(r) for r in rows]
    for p in posts:
        _remember(p)
    return posts


def post_by_url(url: str) -> Post:
    cached = _cached_post(url)
    if cached:
        return cached
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    rows = _get_json(f"{API}/posts?slug={quote(slug)}&_fields={_POST_FIELDS}")
    if not rows:
        raise ComicGone(url)
    post = parse_post(rows[0])
    _remember(post)
    return post


def siblings(part: Part) -> list[Part]:
    """Pozostale czesci serii z wyszukiwarki REST po tytule (bez numeru)."""
    skey = part.series_key
    with _cache_lock:
        hit = _series.get(skey)
    if hit and time.monotonic() - hit[0] < _POST_TTL_SEC:
        return hit[1]
    found: list[Part] = [part]
    if part.number is not None or part.artists:
        q = quote(part.base)
        try:
            rows = _get_json(f"{API}/posts?search={q}&search_columns=post_title&per_page=100&_fields={_POST_FIELDS}")
        except Exception as e:  # noqa: BLE001
            log.info("xyzcomics: szukanie %r: %s", part.base, e)
            rows = []
        for r in rows:
            post = parse_post(r)
            _remember(post)
            if post.id == part.post.id or not wanted(post):
                continue
            other = to_part(post)
            if other.series_key == skey:
                found.append(other)
    with _cache_lock:
        _series[skey] = (time.monotonic(), found)
    return found


def group_posts(posts: list[Post]) -> list[list[Part]]:
    """Serie z gotowej listy wpisow (pelny katalog), bez wyszukiwarki."""
    groups: dict[tuple[str, str], list[Part]] = {}
    singles: list[list[Part]] = []
    for post in posts:
        if not wanted(post):
            continue
        part = to_part(post)
        if part.number is None and not part.artists:
            singles.append([part])
        else:
            groups.setdefault(part.series_key, []).append(part)
    return list(groups.values()) + singles


@dataclass(frozen=True)
class XyzSite:
    origin: str = ORIGIN

    def listing_urls(self, page: int) -> list[str]:
        return [p.url for p in listing_posts(page) if wanted(p)]

    def fetch_comic(self, url: str) -> ParsedComic:
        post = post_by_url(url)
        pc = build_comic(siblings(to_part(post))) if wanted(post) else None
        if pc is None:
            return ParsedComic(origin=ORIGIN, url=url, title="")  # pusty: import go pomija
        return pc

    def fetch_chapter_pages(self, url: str) -> list[str]:
        with _cache_lock:
            _posts.pop(url, None)
        return post_by_url(url).pages

    def owns(self, url: str) -> bool:
        return url.startswith(BASE + "/")

    def iter_catalog(self, pages: range, per_page: int = 100):
        """Pelny katalog: wszystkie wpisy ze stron listy, potem serie. Zwraca ParsedComic."""
        posts: list[Post] = []
        for page in pages:
            try:
                batch = listing_posts(page, per_page=per_page)
            except Exception as e:  # noqa: BLE001
                log.info("xyzcomics: lista strona %d: %s", page, e)
                continue
            if not batch:
                break
            posts += batch
            if page % 10 == 0:
                log.info("xyzcomics: lista do strony %d, %d wpisow", page, len(posts))
        for parts in group_posts(posts):
            pc = build_comic(parts)
            if pc is not None:
                yield pc


SITE = XyzSite()
