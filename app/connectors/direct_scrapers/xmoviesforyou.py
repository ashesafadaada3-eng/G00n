"""xmoviesforyou.com, latest browse scraper (bez pobierania stron postow).

Odrzucony wczesniej za "tylko streamtape"; od 10.2026 kazdy post ma przyciski playmogo
(DoodStream, resolver na telefonie), mxdrop (mixdrop, plik mp4 z serwera, 96-99% udanych
odtworzen w innych zrodlach) i streamtape (odsiewany). Wiekszosc scen to re-upy studyjne,
ktore juz mamy z kanonem (8/10 w probce 2026-10-31), wiec glownie dochodza mirrory.

Lista: `/` i `/page/<n>` (24 wpisy). Kafelek ma komplet metadanych w `alt` miniatury:
  <a href="/<slug>" class="group ..."> <img src="https://xmoviescdn.online/...webp"
     alt="[RealityJunkies] Nicole Aria (Booty Thick / 10.23.2026)">
→ studio (CamelCase, resolver studiow laczy z "Reality Junkies"), obsada, tytul, data.
Dlugosci nie ma ani na liscie, ani w poscie; scena polaczona z kanonem dostaje ja stamtad.

Playback: extractor `xmoviesforyoucom` → `_embed_iframe` (linki <a> do hosterow).
"""
from __future__ import annotations

import html as html_mod
import logging
import re
from datetime import date

from app.connectors.base import RawPerformer, RawPlaybackSource, RawScene, RawStudio
from app.connectors.direct_scrapers._browse_base import (
    BaseBrowseScraper,
    ListingUnavailable,
    phash_fingerprints,
)
from app.connectors.direct_scrapers._wp_rest import cast_names
from app.normalize.text import slugify

log = logging.getLogger(__name__)

_BASE = "https://xmoviesforyou.com"

# Kafelek siatki "Latest Videos" (`class="group ..."`) i karuzeli na stronie 1
# (`data-video-card`) to ten sam link do posta z miniatura i tytulem w alt.
_CARD_RE = re.compile(
    r'<a\s+href="/(?P<slug>[a-z0-9][a-z0-9\-]{9,})"[^>]*>(?P<body>.*?)</a>',
    re.DOTALL,
)
_IMG_RE = re.compile(r'<img\s+src="(?P<src>[^"]+)"\s+alt="(?P<alt>\[[^"]*)"')
# `[Studio] Obsada (Tytul / MM.DD.RRRR)`, data bywa pominieta. Obsada do pierwszego nawiasu,
# tytul do ostatniego (sam moze miec nawiasy: "(part 2)"). Wspolny parse_title gubi tu
# nawias zamykajacy przy dacie, wiec wlasny wzorzec.
_TITLE_RE = re.compile(
    r"^\[(?P<studio>[^\]]{2,40})\]\s*(?P<cast>.+?)\s*\((?P<title>.+?)"
    r"(?:\s*/\s*(?P<m>\d{1,2})\.(?P<d>\d{1,2})\.(?P<y>\d{4}))?\)\s*$"
)


_DATE_ONLY_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$")
# Bez tytulu w nawiasie przed nawiasem bywa tytul zamiast obsady ("Creampie Me And Watch Me
# Pee 15", "Best Of ZZ: Megan Rain", "2017 Compilation").
_NOT_NAMES_RE = re.compile(r"\d|:|\b(?:compilation|best of)\b", re.IGNORECASE)
# Numer produkcji zamiast tytulu: "33690", "33257 / Remastered" (529 scen, 5.11.2026).
_CODE_ONLY_RE = re.compile(r"^\d{4,6}(?:\s*/\s*[A-Za-z ]{0,20})?$")


def _ymd(y: str, m: str, d: str) -> date | None:
    try:
        return date(int(y), int(m), int(d))
    except ValueError:
        return None


def parse_alt(full_title: str) -> tuple[str, str, list[str], date | None] | None:
    """(studio, tytul, obsada, data) z `[Studio] Obsada (Tytul / MM.DD.RRRR)`, None gdy nie pasuje.

    Wpisy bez tytulu maja `[Studio] Nazwa (MM.DD.RRRR)`: wzorzec bral date za tytul, wiec 469
    scen nazywalo sie "01.20.2026" i nie mialo daty premiery (4.11.2026). Tytulem jest wtedy
    nazwa sprzed nawiasu, a obsada tylko wtedy, gdy wyglada na nazwiska.
    """
    tm = _TITLE_RE.match(full_title)
    if not tm:
        return None
    sname, cast, title = tm.group("studio").strip(), tm.group("cast").strip(), tm.group("title").strip()
    released = _ymd(tm.group("y"), tm.group("m"), tm.group("d")) if tm.group("y") else None
    dm = _DATE_ONLY_RE.match(title)
    if dm or _CODE_ONLY_RE.match(title):
        names = [] if _NOT_NAMES_RE.search(cast) else cast_names(cast)
        if any(len(n.split()) > 3 for n in names):
            names = []
        return sname, cast, names, _ymd(dm.group(3), dm.group(1), dm.group(2)) if dm else released
    return sname, title, cast_names(cast), released


class XMoviesForYouScraper(BaseBrowseScraper):
    sitetag = "xmoviesforyoucom"

    def _listing_url(self, page: int) -> str:
        return f"{_BASE}/" if page <= 1 else f"{_BASE}/page/{page}"

    def crawl_page(self, page: int) -> list[RawScene] | None:
        # Status i strona Cloudflare przez wspolne haki bazy: wczesniej kazda odpowiedz szla do
        # parsera, wiec zablokowana strona dawala [] i deep-crawl bral ja za koniec katalogu
        # (przeglad 2026-11-12).
        try:
            res = self._get_page(self._listing_url(page))
        except Exception as e:
            raise ListingUnavailable(f"{self.sitetag} strona {page}: {type(e).__name__}: {e}") from e
        html = self._listing_text(res, page)
        if html is None:
            return []

        out: list[RawScene] = []
        seen: set[str] = set()
        for m in _CARD_RE.finditer(html):
            scene_url = f"{_BASE}/{m.group('slug')}"
            im = _IMG_RE.search(m.group("body"))
            if scene_url in seen or not im:
                continue
            seen.add(scene_url)
            raw = self._scene(scene_url, html_mod.unescape(im.group("alt")).strip(), im.group("src"))
            if raw is not None:
                out.append(raw)
        log.info("xmoviesforyou browse page %d: %d scenes", page, len(out))
        if not seen:
            return self._no_scene_links(page)
        return self._page_scenes(page, len(seen), out, failed=0)

    def _scene(self, scene_url: str, full_title: str, thumbnail_url: str) -> RawScene | None:
        parsed = parse_alt(full_title)
        if parsed is None:
            log.info("xmoviesforyou: tytul bez [Studio] Obsada (Tytul), pomijam %s (%r)", scene_url, full_title[:80])
            return None
        sname, title, names, released = parsed
        studio = RawStudio(external_id=f"{self.sitetag}:studio:{slugify(sname)}", name=sname, slug=slugify(sname))
        performers = [
            RawPerformer(external_id=f"{self.sitetag}:performer:{slugify(n)}", name=n)
            for n in names
        ]
        fingerprints = phash_fingerprints(thumbnail_url, referer=_BASE + "/")
        return RawScene(
            external_id=f"{self.sitetag}:{scene_url}",
            title=title,
            release_date=released,
            url=scene_url,
            studio=studio,
            performers=performers,
            fingerprints=fingerprints,
            playback_sources=[
                RawPlaybackSource(origin=f"tube:{self.sitetag}", page_url=scene_url, thumbnail_url=thumbnail_url)
            ],
        )
