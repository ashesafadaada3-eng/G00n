"""xtapes.la, sceny (wszystkie wpisy poza kategoria Full Movies). Dodany 12.11.2026.

Filmy z tego serwisu bierze osobny konektor (`app/connectors/xtapes.py`). Scen jest ok. 30
dziennie, glownie studia w dniu premiery. Ocena 12.11.2026: z 39 wpisow sprzed tygodnia 35 juz
mielismy (27 z galaxyporn albo porndish), ale tu te same sceny graja natywnie: odtwarzacz vp
(65s.io, 38x.io, `hosters/vplayer.py`) 95% udanych startow w 4 s bez WebView, a galaxyporn gra
w 100% przez WebView z reklamami, porndish w 57%. Dlatego xtapes stoi na liscie zrodel sceny
przed innymi (`scenes._resolve_rank`).

Lista z REST WordPressa, jak filmy, tylko bez kategorii 1766:
- obsada to tagi (`post_tag`), gatunki to kategorie bez nawiasow,
- tytul bywa "Tytul - Obsada", "Studio - Obsada - Tytul", "Obsada - Tytul" (czlony rozdziela
  polpauza) albo samo zdanie, wiec odcinamy czlony zlozone z samej obsady i czlon rowny studiu,
- studio: tytul z odtwarzacza vp ("PublicAgent - Salome Salvi - Filipino Student...") podaje
  konkretna strone, kategoria w nawiasie tylko siec ("[FakeHub]"), a 28 ze 100 wpisow nie ma
  jej wcale. Najpierw odtwarzacz, potem kategoria.
Strona wpisu (przez proxy, Cloudflare daje VPS-owi 403) ma ramki odtwarzaczy. Dlugosci serwis
nie podaje nigdzie, liczymy ja z listy segmentow HLS (65s i 38x tej samej sceny: 1851 s oba).
Miniatura to plakat odtwarzacza (1280x720, VPS dostaje 200); og:image to kwadrat 200x200 na
44x.io, ktore VPS-owi daje 403, wiec tylko jako zapas.

Odtwarzanie: extractor `xtapes` -> `_embed_iframe` (ramki 65s/38x -> vplayer, HLS direct).
"""
from __future__ import annotations

import html
import logging
import re
from typing import Any

from app.config import get_settings
from app.connectors.base import RawPerformer, RawPlaybackSource, RawScene, RawStudio, RawTag
from app.connectors.direct_scrapers._browse_base import phash_fingerprints
from app.connectors.direct_scrapers._wp_rest import CAST_SPLIT_RE, TITLE_SEP_RE, BaseWpRestScraper
from app.extractors._fetch import FetchResult, page_get
from app.extractors.hosters import vplayer
from app.normalize.jsonld import iso_date
from app.normalize.text import slugify

log = logging.getLogger(__name__)

#: Kategoria "Full Movies", te wpisy bierze konektor filmow.
_MOVIES_CATEGORY = 1766
_IFRAME_RE = re.compile(r"""<iframe[^>]+src=["'](https?://[^"']+)["']""", re.IGNORECASE)
_OG_IMAGE_RE = re.compile(r"""property=["']og:image["']\s+content=["']([^"']+)""", re.IGNORECASE)
_BRACKET_RE = re.compile(r"\[([^\]]+)\]")
_VP_BRACKET_STUDIO_RE = re.compile(r"^\[([^\]]{2,40})\]")
_TAGS_RE = re.compile(r"<[^>]+>")


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", html.unescape(text).lower())


def _is_cast(part: str, cast: set[str]) -> bool:
    names = [n for n in CAST_SPLIT_RE.split(part) if n.strip()]
    return bool(names) and all(_key(n) in cast for n in names)


def studio_name(vp_title: str | None, categories: list[str], cast: set[str]) -> str | None:
    """Studio z tytulu odtwarzacza ("Studio - Obsada - Tytul", "[Studio] Obsada - Tytul"),
    a bez niego z kategorii w nawiasie ("[DDF] / [PornWorld]" -> PornWorld, "[Blacked /
    BlackedRAW]" -> Blacked)."""
    if vp_title:
        if m := _VP_BRACKET_STUDIO_RE.match(vp_title):
            return m.group(1).strip()
        parts = [p.strip() for p in TITLE_SEP_RE.split(vp_title)]
        first = parts[0]
        # "Tytul - Obsada" to nie studio; "Obsada - Tytul" tez nie.
        if (
            len(parts) >= 2
            and 2 <= len(first) <= 30
            and len(first.split()) <= 3
            and not _is_cast(first, cast)
            and not (len(parts) == 2 and _is_cast(parts[1], cast))
        ):
            return first
    for cat in categories:
        if found := _BRACKET_RE.findall(cat):
            return found[-1].split(" / ")[0].strip() or None
    return None


def clean_title(title: str, studio: str | None, cast: set[str]) -> str:
    """Tytul bez czlonow z sama obsada i bez studia na poczatku."""
    parts = [p.strip() for p in TITLE_SEP_RE.split(title) if p.strip()]
    keep = [p for p in parts if not _is_cast(p, cast)]
    if len(keep) > 1 and studio and _key(keep[0]) == _key(studio):
        keep = keep[1:]
    return " - ".join(keep) or title


class XtapesScraper(BaseWpRestScraper):
    sitetag = "xtapes"
    base_url = "https://xtapes.la"
    # REST jest caly po dacie, ale jeden wpis to ~4,6 s (strona przez proxy i HLS), a przez
    # 6 h miedzy przebiegami przybywa ok. 8 scen: browse-latest bierze 40 najnowszych, reszte
    # katalogu deep-crawl (jako backfill).
    latest_pages = 2

    def __init__(self) -> None:
        self._proxy = get_settings().brightdata_proxy_url

    def _listing_url(self, page: int) -> str:
        return (
            f"{self.base_url}/wp-json/wp/v2/posts?categories_exclude={_MOVIES_CATEGORY}"
            f"&per_page={self.per_page}&page={page}&_embed=wp:term"
            "&_fields=id,date,link,title,content,_links,_embedded"
        )

    def _get(self, url: str) -> FetchResult:
        # Cloudflare daje VPS-owi 403 na cale xtapes.la, wiec od razu przez proxy (jak filmy).
        return page_get(url, timeout=self._timeout, proxy=self._proxy)

    def _scene(self, p: dict[str, Any]) -> RawScene | None:
        link = (p.get("link") or "").strip()
        raw_title = html.unescape((p.get("title") or {}).get("rendered", "")).strip()
        if not link or not raw_title:
            return None
        categories: list[str] = []
        names: list[str] = []
        for group in (p.get("_embedded") or {}).get("wp:term") or []:
            for term in group or []:
                name = html.unescape(term.get("name") or "").strip()
                if name and term.get("taxonomy") == "category":
                    categories.append(name)
                elif name and term.get("taxonomy") == "post_tag":
                    names.append(name)

        res = self._get(link)
        if res.status_code in (404, 410):
            return None
        res.raise_for_status()
        frames = list(dict.fromkeys(_IFRAME_RE.findall(res.text)))
        if not frames:
            log.info("xtapes: wpis bez odtwarzacza %s", link)
            return None
        players = [f for f in frames if vplayer.matches(f)]
        info = vplayer.meta(players[0], timeout=self._timeout) if players else {}
        duration = next(
            (d for f in players[:2] if (d := vplayer.duration_sec(f, timeout=self._timeout))), None
        )
        if duration is None:
            # Wpis z samym 74k.io (bez vplayera): dlugosc ze spakowanego odtwarzacza, inaczej
            # scena wypada z feedu (22.11.2026, app/extractors/duration_extract.py).
            from app.extractors.duration_extract import embedded_hoster_length

            duration = embedded_hoster_length(res.text, link)

        cast = {_key(n) for n in names}
        sname = studio_name(info.get("title"), categories, cast)
        studio = (
            RawStudio(external_id=f"{self.sitetag}:studio:{slugify(sname)}", name=sname, slug=slugify(sname))
            if sname and slugify(sname)
            else None
        )
        og = _OG_IMAGE_RE.search(res.text)
        thumb = info.get("poster") or (html.unescape(og.group(1)) if og else None)
        fingerprints = phash_fingerprints(thumb, referer=self.base_url + "/")
        desc = _TAGS_RE.sub(" ", (p.get("content") or {}).get("rendered") or "")
        desc = re.sub(r"\s+", " ", html.unescape(desc)).strip() or None

        return RawScene(
            external_id=f"{self.sitetag}:{link}",
            title=clean_title(raw_title, sname, cast),
            description=desc,
            release_date=iso_date(p.get("date")),
            duration_sec=duration,
            url=link,
            studio=studio,
            performers=[
                RawPerformer(external_id=f"{self.sitetag}:performer:{slugify(n)}", name=n)
                for n in dict.fromkeys(names)
                if slugify(n)
            ],
            tags=[
                RawTag(external_id=f"{self.sitetag}:tag:{slugify(c)}", name=c, slug=slugify(c))
                for c in categories
                if not _BRACKET_RE.search(c) and slugify(c)
            ],
            fingerprints=fingerprints,
            playback_sources=[
                RawPlaybackSource(
                    origin=f"tube:{self.sitetag}", page_url=link, thumbnail_url=thumb, duration_sec=duration
                )
            ],
        )
