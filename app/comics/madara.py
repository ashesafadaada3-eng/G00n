"""Strony komiksow na motywie WordPressa Madara (allporncomic.com, novelcrow.com, 26.11.2026).

Oba serwisy dzialaja wprost z VPS (Cloudflare tylko pasywnie), bez API JSON dla mang, wiec
czytamy HTML:
  - lista najnowszych (`m_orderby=latest`, 24 na strone): allporncomic /porncomic/page/N/,
    novelcrow tylko przez wyszukiwarke (/page/N/?s&post_type=wp-manga), bo /comic/ to 404;
  - strona komiksu: tytul, okladka (lazy, prawdziwy adres w data-src), opis, pola
    "summary-heading" (Artist, Genre, Parodies, Characters, Type, Status) i rozdzialy
    (li.wp-manga-chapter, najnowszy pierwszy, z data i wyswietleniami);
  - strona rozdzialu: obrazki .wp-manga-chapter-img (data-src albo src, ze spacjami).
Obrazki z cdn.allporncomic.com i novelcrow.com ida bez Referera, telefon pobiera je sam.

Pola o tej samej tresci nazywaja sie roznie: novelcrow trzyma postaci w taksonomii
"comic-author", a parodie w "comic-tag", dlatego rodzaj bierzemy z naglowka pola.
"""
from __future__ import annotations

import html as html_lib
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from app.comics.parsed import ParsedChapter, ParsedComic
from app.extractors._fetch import page_get

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Site:
    origin: str
    base: str
    comic_path: str

    def latest_url(self, page: int) -> str:
        if self.origin == "novelcrow":
            prefix = f"{self.base}/page/{page}/" if page > 1 else f"{self.base}/"
            return f"{prefix}?s&post_type=wp-manga&m_orderby=latest"
        prefix = f"{self.base}/{self.comic_path}/page/{page}/" if page > 1 else f"{self.base}/{self.comic_path}/"
        return f"{prefix}?m_orderby=latest"

    def comic_url_re(self) -> re.Pattern:
        return re.compile(
            r'href=["\'](' + re.escape(self.base) + "/" + re.escape(self.comic_path) + r'/[^/"\'?#]+/)["\']'
        )

    # Wspolny interfejs stron komiksow (app/comics/sites.py).
    def listing_urls(self, page: int) -> list[str]:
        return parse_listing(self, fetch(self.latest_url(page)))

    def fetch_comic(self, url: str) -> ParsedComic:
        return fetch_comic(self, url)

    def fetch_chapter_pages(self, url: str) -> list[str]:
        return fetch_chapter_pages(url)

    def owns(self, url: str) -> bool:
        return url.startswith(self.base + "/")


SITES: dict[str, Site] = {
    "allporncomic": Site("allporncomic", "https://allporncomic.com", "porncomic"),
    "novelcrow": Site("novelcrow", "https://novelcrow.com", "comic"),
}

# Naglowek pola -> rodzaj. Sprawdzane po kolei, pierwszy pasujacy wygrywa.
_FIELD_KINDS = (
    ("artist", "artist"),
    ("author", "artist"),
    ("genre", "genre"),
    ("categor", "genre"),
    ("parod", "parody"),
    ("series", "parody"),
    ("character", "character"),
    ("tag", "tag"),
    ("type", "type"),
    ("status", "status"),
    ("alternative", "alternative"),
    ("rank", "rank"),
)


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _text(fragment: str | None) -> str:
    if not fragment:
        return ""
    return _WS_RE.sub(" ", html_lib.unescape(_TAG_RE.sub(" ", fragment))).strip()


def fetch(url: str, timeout: float = 30.0) -> str:
    r = page_get(url, timeout=timeout)
    if r.status_code == 404:
        raise ComicGone(url)
    r.raise_for_status()
    return r.text


class ComicGone(Exception):
    """Strona komiksu albo rozdzialu zwraca 404."""


def parse_listing(site: Site, page_html: str) -> list[str]:
    """Adresy komiksow z listy, w kolejnosci strony, bez powtorzen i bez samej listy."""
    out: list[str] = []
    listing_root = f"{site.base}/{site.comic_path}/"
    for url in site.comic_url_re().findall(page_html):
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if url != listing_root and slug not in _NOT_COMICS and url not in out:
            out.append(url)
    return out


# Adresy pod /comic/, ktore nie sa komiksami (kanal RSS novelcrow).
_NOT_COMICS = frozenset({"feed", "page", "amp"})


_DATE_FORMATS = ("%B %d, %Y", "%b %d, %Y", "%d/%m/%Y", "%Y-%m-%d")


# Swiezy rozdzial (mniej wiecej do tygodnia) nie ma daty, tylko plakietke NEW z
# title="18 hours ago". Do 29.11.2026 taki rozdzial wchodzil bez daty, wiec nowy komiks mial
# pusta date i "najnowsze" stawialy go na koncu listy, az strona po kilku dniach pokazala date.
_RELATIVE_RE = re.compile(
    r"(\d+|an?|one)\s+(sec(?:ond)?|min(?:ute)?|hour|day|week|month|year)s?\s+ago", re.I
)
_RELATIVE_UNIT = {
    "sec": timedelta(seconds=1), "min": timedelta(minutes=1), "hou": timedelta(hours=1),
    "day": timedelta(days=1), "wee": timedelta(weeks=1), "mon": timedelta(days=30),
    "yea": timedelta(days=365),
}


def _parse_date(value: str, now: datetime | None = None) -> date | None:
    value = value.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    now = now or datetime.now(UTC)
    low = value.lower()
    if low in ("today", "just now"):
        return now.date()
    if low == "yesterday":
        return (now - timedelta(days=1)).date()
    m = _RELATIVE_RE.search(low)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else 1
        return (now - n * _RELATIVE_UNIT[m.group(2)[:3]]).date()
    return None


_SIZE_SUFFIX_RE = re.compile(r"-\d{2,4}x\d{2,4}(?=\.(?:jpe?g|png|webp|gif)$)", re.I)


def original_image(url: str | None) -> str | None:
    """Miniatura WordPressa "okladka-193x278.jpg" -> pelny plik "okladka.jpg"."""
    return _SIZE_SUFFIX_RE.sub("", url) if url else url


def parse_comic(site: Site, url: str, page_html: str) -> ParsedComic:
    title_m = re.search(r'<div class="post-title">(.*?)</div>', page_html, re.S)
    title = _text(title_m.group(1)) if title_m else ""
    # "HOT" i "NEW" to plakietki motywu doklejane w <span> do tytulu.
    title = re.sub(r"^(?:HOT|NEW)\s+", "", title).strip()
    pc = ParsedComic(origin=site.origin, url=url, title=title)

    id_m = re.search(r'data-post=["\'](\d+)["\']', page_html) or re.search(r'data-id=["\'](\d+)["\']', page_html)
    pc.external_id = id_m.group(1) if id_m else None

    img_m = re.search(r'<div class="summary_image">.*?<img([^>]+)>', page_html, re.S)
    if img_m:
        attrs = img_m.group(1)
        src = re.search(r'data-src=["\']([^"\']+)["\']', attrs) or re.search(r'\ssrc=["\']([^"\']+)["\']', attrs)
        if src and "dflazy" not in src.group(1):
            pc.cover_url = src.group(1).strip()

    # Opis: akapity zaraz po "summary__content". Na novelcrow w srodku siedzi blok reklamy
    # (zagniezdzony div), wiec nie tniemy na pierwszym </div>.
    desc_at = page_html.find('class="summary__content')
    if desc_at >= 0:
        chunk = page_html[desc_at:desc_at + 6000]
        chunk = chunk.split('class="c-chapter-readmore', 1)[0].split("listing-chapters_wrap", 1)[0]
        paras = re.findall(r"<p[^>]*>(.*?)</p>", chunk, re.S)
        desc = " ".join(_text(p) for p in paras if _text(p))
        pc.description = desc[:4000] or None

    for m in re.finditer(
        r'<div class="summary-heading">\s*<h5>\s*(.*?)\s*</h5>\s*</div>\s*<div class="summary-content">(.*?)</div>',
        page_html, re.S,
    ):
        label = _text(m.group(1)).lower()
        kind = next((k for key, k in _FIELD_KINDS if key in label), None)
        if kind is None:
            continue
        names = [_text(a) for a in re.findall(r"<a[^>]*>(.*?)</a>", m.group(2), re.S)]
        names = [n for n in names if n]
        if kind == "rank":
            vm = re.search(r"has\s+([\d.,]+)\s*([KkMm]?)\s+views", _text(m.group(2)))
            if vm:
                mult = {"k": 1_000, "m": 1_000_000}.get(vm.group(2).lower(), 1)
                pc.rank_views = int(float(vm.group(1).replace(",", "")) * mult)
            continue
        if kind in ("type", "status"):
            value = names[0] if names else _text(m.group(2))
            setattr(pc, "kind" if kind == "type" else "status", value[:32] or None)
        elif kind == "artist":
            pc.artists += [n for n in names if n not in pc.artists]
        elif kind == "genre":
            pc.genres += names
        elif kind == "tag":
            pc.tags += names
        elif kind == "parody":
            pc.parodies += names
        elif kind == "character":
            pc.characters += names

    items = re.findall(r'<li class="wp-manga-chapter[^"]*">(.*?)</li>', page_html, re.S)
    chapters: list[ParsedChapter] = []
    for raw in items:
        a = re.search(r'<a href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', raw, re.S)
        if not a:
            continue
        date_m = re.search(r'chapter-release-date[^>]*>(.*?)</span>', raw, re.S)
        date_text = _text(date_m.group(1)) if date_m else ""
        if date_m and not date_text:
            new_m = re.search(r"""title=["']([^"']+)["']""", date_m.group(1))
            date_text = new_m.group(1) if new_m else ""
        views_m = re.search(r'class="view"[^>]*>.*?([\d,.]+)\s*</span>', raw, re.S)
        chapters.append(ParsedChapter(
            url=a.group(1).strip(),
            title=_text(a.group(2)) or None,
            position=0,
            released_at=_parse_date(date_text) if date_text else None,
            views=int(re.sub(r"[^\d]", "", views_m.group(1)) or 0) if views_m else 0,
        ))
    # Strona podaje najnowszy rozdzial pierwszy. Ten sam adres bywa na liscie dwa razy
    # (allporncomic "Misc Sets"), zostaje jeden.
    seen_urls: set[str] = set()
    chapters = [c for c in chapters if not (c.url in seen_urls or seen_urls.add(c.url))]
    chapters.reverse()
    for i, ch in enumerate(chapters):
        ch.position = i
    pc.chapters = chapters
    return pc


def parse_chapter_pages(page_html: str) -> list[str]:
    reading = re.search(r'<div class="reading-content">(.*)', page_html, re.S)
    scope = reading.group(1) if reading else page_html
    urls: list[str] = []
    for tag in re.findall(r"<img[^>]+wp-manga-chapter-img[^>]*>", scope):
        src = re.search(r'data-src=["\']\s*([^"\']+?)\s*["\']', tag) or re.search(r'\ssrc=["\']\s*([^"\']+?)\s*["\']', tag)
        # Encje w adresie ("I&#039;m") daja 404 na CDN (novelcrow, 29.11.2026).
        url = html_lib.unescape(src.group(1)) if src else ""
        if url.startswith("http") and url not in urls:
            urls.append(url)
    return urls


def fetch_comic(site: Site, url: str) -> ParsedComic:
    page_html = fetch(url)
    pc = parse_comic(site, url, page_html)
    if not pc.chapters and "manga-chapters-holder" in page_html:
        # Motyw potrafi doladowac liste rozdzialow osobnym zapytaniem (dlugie serie).
        try:
            from curl_cffi import requests as cf

            r = cf.post(url.rstrip("/") + "/ajax/chapters/", impersonate="chrome", timeout=30,
                        headers={"Referer": url, "X-Requested-With": "XMLHttpRequest"})
            if r.status_code == 200:
                pc.chapters = parse_comic(site, url, r.text).chapters
        except Exception as e:  # noqa: BLE001
            log.info("comics: rozdzialy ajax %s: %s", url, e)
    return pc


def fetch_chapter_pages(url: str) -> list[str]:
    return parse_chapter_pages(fetch(url))


def site_for_url(url: str) -> Site | None:
    for site in SITES.values():
        if url.startswith(site.base + "/"):
            return site
    return None
