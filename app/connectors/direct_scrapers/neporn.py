"""neporn.com, latest-vids browse scraper (KVS engine).

Dołączony 2026-06-10 (user request). Paysite re-upload (HardX, DAP itp.),
~40k+ scen po numeracji video id.

Sygnały per scena:
  - JSON-LD VideoObject: name, description, uploadDate, thumbnailUrl
    (uwaga: bywa zmanglowany "https:https://...", normalizujemy)
  - `<meta property="video:duration">` = sekundy wprost
  - Performerzy: `<a class="link" href="https://neporn.com/models/<slug>/">`
    (nazwa w spanie z ikoną, bierzemy slug i tytułujemy). Świeże uploady NIE mają
    jeszcze linków modelek, fallback: flashvars `video_tags` (na świeżych scenach
    to czyste nazwiska, np. "emily willis, gianna dior"); bierzemy wpisy 2-3 słowa
    obecne w tytule i bez generycznych fraz (stoplist), bo starsze sceny mają tam
    też szum ("deep throat", "natural tits", "hd porn").
  - Kategorie: linki `/categories/<slug>/` w bloku info (tagi z `/tags/` to szum
    typu "hd porn", "2020", pomijamy)

Studio: brak strukturalnego pola, tytuł bywa "- HardX Update - ..." ale format
niespójny, zostawiamy fuzzy matchowi po tytule.

Listing: standard KVS `/latest-updates/N/` (24 sceny/strona).
Playback: KVS function/0 + license → `_kvs.resolve_kvs` server-side; finalny
`data001.neporn.com/remote_control.php?time=...` portable cross-IP
(test 2026-06-10: VPS resolve → lokalny ISP 206 video/mp4).
"""
from __future__ import annotations

import logging
import re

from app.connectors.base import RawPerformer, RawPlaybackSource, RawScene, RawTag
from app.connectors.direct_scrapers._browse_base import (
    BaseBrowseScraper,
    meta_content,
    phash_fingerprints,
)
from app.connectors.direct_scrapers._wp_rest import CAST_SPLIT_RE
from app.normalize.jsonld import iso_date, video_object

log = logging.getLogger(__name__)

_BASE = "https://neporn.com"

_SCENE_URL_RE = re.compile(r'href="(https://neporn\.com/video/(\d+)/[^"]+)"')
_MODEL_LINK_RE = re.compile(r'href="https://neporn\.com/models/([a-z0-9\-]+)/"', re.IGNORECASE)
_CATEGORY_LINK_RE = re.compile(
    r'href="https://neporn\.com/categories/([a-z0-9\-]+)/"\s*>\s*([^<]+?)\s*<', re.IGNORECASE
)
_VIDEO_TAGS_RE = re.compile(r"video_tags:\s*'([^']*)'")

# Słowa dyskwalifikujące wpis z video_tags jako nazwisko (generyczne frazy typu
# "deep throat" / "natural tits" przechodzą test "jest w tytule" zbyt często).
_PERF_STOPWORDS = frozenset(
    "porn sex tits ass anal throat cum blow blowjob dick cock pussy fuck fucking "
    "scene scenes hd milf teen big small double penetration facial creampie "
    "threesome amateur petite latina blonde brunette".split()
)


# "DIRTYAUDITIONS - CHLOE CHERRY", "DIRTYAUDITIONS - SUMMER VIXEN AND OCTAVIA RED": takie
# wpisy nie maja ani linkow do modelek, ani nazwiska w video_tags (19 z 41 scen bez obsady
# w tygodniu do 7.11.2026, GOON-AJ). Po myslniku same nazwiska, 2-3 slowa kazde.
# Tylko WIELKIMI literami i ze studiem z jednego slowa (TRUEANAL, NYMPHO, SWALLOWED): czesciej
# jest odwrotnie, "Aidra Fox - Unexpected Dinner Guest", i tytul wszedlby jako osoba.
_STUDIO_DASH_CAST_RE = re.compile(r"^\s*[A-Z0-9]{3,30}\s+-\s+(.+?)\s*$")


def _cast_from_studio_dash_title(title: str) -> list[str]:
    m = _STUDIO_DASH_CAST_RE.match(title)
    if not m or title != title.upper():
        return []
    names = [n for n in CAST_SPLIT_RE.split(m.group(1)) if n]
    out: list[str] = []
    for n in names:
        words = n.split()
        if not (2 <= len(words) <= 3) or not all(w.isalpha() for w in words):
            return []
        if any(w.casefold() in _PERF_STOPWORDS for w in words):
            return []
        out.append(" ".join(w.capitalize() for w in words))
    return out


def _name_from_slug(slug: str) -> str:
    """`emily-willis` → `Emily Willis`."""
    return " ".join(w.capitalize() for w in slug.split("-") if w)


def _name_from_title(title: str, first: str) -> str | None:
    """`Sandra Fox double hard fucking` + `sandra` → `Sandra Fox`; None, gdy w tytule po
    imieniu nie ma slowa z wielkiej litery (wtedy samo imie odpada w filtrze 2-3 slow)."""
    tokens = title.split()
    for i, tok in enumerate(tokens[:-1]):
        nxt = tokens[i + 1]
        if (
            tok.casefold() == first.casefold()
            and nxt[:1].isupper()
            and nxt.isalpha()
            and nxt.casefold() not in _PERF_STOPWORDS
        ):
            return f"{tok} {nxt}"
    return None


class NepornScraper(BaseBrowseScraper):
    sitetag = "neporncom"

    def _listing_url(self, page: int) -> str:
        if page <= 1:
            return f"{_BASE}/latest-updates/"
        return f"{_BASE}/latest-updates/{page}/"

    def _extract_scene_urls(self, listing_html: str) -> list[str]:
        return list(dict.fromkeys(m.group(1) for m in _SCENE_URL_RE.finditer(listing_html)))

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        video = video_object(detail_html) or {}

        title = (video.get("name") or meta_content(detail_html, property="og:title") or "").strip()
        # Tytuły bywają z wiszącym separatorem na początku ("- HardX Update - ...").
        title = title.lstrip("- ").strip()
        if not title:
            return None

        id_m = re.search(r"/video/(\d+)/", scene_url)
        video_id = id_m.group(1) if id_m else None

        duration_sec: int | None = None
        dur_meta = meta_content(detail_html, property="video:duration")
        if dur_meta and dur_meta.isdigit():
            duration_sec = int(dur_meta)

        release_date = iso_date(video.get("uploadDate"))
        description = (video.get("description") or "").strip() or None
        thumbnail_url = (video.get("thumbnailUrl") or "").strip() or None
        if thumbnail_url:
            # JSON-LD emituje "https:https://cdn...", utnij zdublowany scheme.
            thumbnail_url = re.sub(r"^https?:(?=https?://)", "", thumbnail_url)

        performers: list[RawPerformer] = []
        seen_perf: set[str] = set()
        for m in _MODEL_LINK_RE.finditer(detail_html):
            slug = m.group(1)
            if slug in seen_perf:
                continue
            seen_perf.add(slug)
            performers.append(
                RawPerformer(
                    external_id=f"{self.sitetag}:model:{slug}",
                    name=_name_from_slug(slug),
                )
            )
        # Fallback dla świeżych uploadów bez linków modelek: nazwiska z flashvars
        # video_tags, 2-3 słowa, obecne w tytule, bez generycznych fraz.
        title_cf = title.casefold()
        tags_m = _VIDEO_TAGS_RE.search(detail_html)
        for entry in (tags_m.group(1).split(",") if tags_m else []):
            entry = entry.strip()
            words = entry.split()
            # Od 1.11.2026 video_tags ma samo imie ("sandra"), a pelne nazwisko jest tylko w
            # tytule ("Sandra Fox double hard fucking"); obsada nowych scen zniknela (GOON-AJ).
            # Imie z tagu plus nastepne slowo tytulu, gdy jest z wielkiej litery.
            if len(words) == 1:
                entry = _name_from_title(title, words[0]) or entry
                words = entry.split()
            if not (2 <= len(words) <= 3):
                continue
            if any(w.casefold() in _PERF_STOPWORDS for w in words):
                continue
            if entry.casefold() not in title_cf:
                continue
            slug = entry.casefold().replace(" ", "-")
            if slug in seen_perf:
                continue
            seen_perf.add(slug)
            performers.append(
                RawPerformer(
                    external_id=f"{self.sitetag}:model:{slug}",
                    name=_name_from_slug(slug),
                )
            )

        if not performers:
            for name in _cast_from_studio_dash_title(title):
                slug = name.casefold().replace(" ", "-")
                if slug not in seen_perf:
                    seen_perf.add(slug)
                    performers.append(RawPerformer(external_id=f"{self.sitetag}:model:{slug}", name=name))

        tags: list[RawTag] = []
        seen_tag: set[str] = set()
        for m in _CATEGORY_LINK_RE.finditer(detail_html):
            slug, name = m.group(1), m.group(2).strip()
            if not name or slug in seen_tag:
                continue
            seen_tag.add(slug)
            tags.append(RawTag(external_id=f"{self.sitetag}:tag:{slug}", name=name, slug=slug))

        # Phash z KVS screenshotów, niski hit-rate oczekiwany (jak porn00),
        # graceful miss → composite scoring (performer+title+duration).
        fingerprints = phash_fingerprints(thumbnail_url, referer=_BASE + "/")

        playback_sources = [
            RawPlaybackSource(
                origin=f"tube:{self.sitetag}",
                page_url=scene_url,
                duration_sec=duration_sec,
                thumbnail_url=thumbnail_url,
            )
        ]

        return RawScene(
            external_id=f"{self.sitetag}:{video_id or scene_url}",
            title=title,
            description=description,
            release_date=release_date,
            duration_sec=duration_sec,
            url=scene_url,
            performers=performers,
            tags=tags,
            fingerprints=fingerprints,
            playback_sources=playback_sources,
        )
