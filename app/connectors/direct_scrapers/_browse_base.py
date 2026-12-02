"""BaseBrowseScraper, latest-vids browse mode (vs search-by-performer).

Wzorzec: tube'y typu shyfap/freshporno/porn00/fullmovies/pornxp mają bogatą
metadata (title, studio, performers, tags, duration, release_date, description)
na detail page'u, wystarczy do canonical fuzzy match w resolverze. Browse mode
iteruje "latest" page (sorted by upload date) i fetchuje detail per scene.

Różnica vs `BaseSearchScraper`:
  - **search**: tube wyszukuje sceny po performer name (dla performer-driven
    backfill). Wymaga znanego performera.
  - **browse**: tube listuje newest scenes (latest-vids endpoint). Nie wymaga
    żadnego query, chodzi o świeże sceny independent of performer state.

Browse jest komplementarny do search:
  - search łapie sceny dla **znanych performerów** (TPDB/StashDB → tube)
  - browse łapie **świeże sceny** których performer może być new dla nas
    (nowicjuszka w branży nie jeszcze w TPDB → mamy ją z browse → później
    canonical TPDB ingest mergeuje)

Subclass dostarcza HTML parsing (listing → scene URLs + detail → RawScene).
"""
from __future__ import annotations

import abc
import io
import logging
import re
from collections.abc import Iterator

import httpx

from app.connectors.base import RawFingerprint, RawScene
from app.connectors.direct_scrapers.base import BaseDirectTubeScraper
from app.extractors._fetch import is_challenge_page, page_get

log = logging.getLogger(__name__)


class ListingUnavailable(RuntimeError):
    """Strona listingu nie dala scen, a to NIE jest koniec katalogu (przeglad kodu 2.11.2026).

    Wczesniej zablokowany listing (403/429/5xx, strona Cloudflare) albo strona, na ktorej
    padly wszystkie sceny, wracaly jako [] = koniec katalogu: deep-crawl przesuwal kursor,
    po trzech takich stronach oznaczal serwis jako przejrzany (swept_once), a stary katalog
    wchodzil potem jako nowosci. Teraz:
      - blokada / bledy pobran: deep-crawl nie rusza kursora, browse-latest konczy
        przebieg jako failed (z powodem w ingest_runs.errors),
      - `rejected_only`: linki byly, pobrania przeszly, ale parser i bramki odrzucily
        wszystko. To bywa normalne (bramka obsady, 100% smieci na stronie vjav), wiec
        deep-crawl liczy taka strone jak pusta, a browse-latest idzie dalej.
      - `skipped_only` (szczegolny `rejected_only`): wszystkie sceny pominiete celowo
        (`SceneSkipped`, np. 8-minutowe wycinki yesporn). Gdy przebieg browse-latest nie dal
        nic poza takimi stronami, konczy sie bez bledu, z liczba pominietych w ingest_runs.
    """

    def __init__(
        self, message: str, *, rejected_only: bool = False, skipped_only: bool = False
    ) -> None:
        super().__init__(message)
        self.rejected_only = rejected_only or skipped_only
        self.skipped_only = skipped_only


class SceneSkipped(Exception):
    """`_parse_detail` pomija scene celowo, to nie blad parsera ani zmiana strony (3.11.2026).
    Strona z samymi takimi scenami nie jest awaria listingu, patrz `ListingUnavailable`."""


# Strona wyzwania zamiast listingu rozpoznaje `is_challenge_page` (app/extractors/_fetch.py).
# Strona za koncem katalogu: wiele serwisow (KVS, WordPress) oddaje 404, nie pusta liste.
_END_STATUSES = frozenset({404, 410})


class BaseBrowseScraper(BaseDirectTubeScraper, abc.ABC):
    """Subclass dostarcza listing/detail parsing. Base flow:
      1. for page in 1..max_pages:
      2.   GET listing_url(page)
      3.   extract scene URLs
      4.   for each URL:
      5.     GET scene detail page
      6.     parse → RawScene with rich metadata
      7.     yield
    """

    _timeout: float = 30.0
    """HTTP timeout per request."""

    _proxy: str | None = None
    """Opcjonalny proxy (http://user:pass@host:port) dla listing+detail fetchy.
    Ustawiany przez scrapery tubów blokujących VPS IP (superporn → Bright Data
    ISP proxy). None = bezpośredni fetch (domyślnie)."""

    def _get_page(self, url: str):
        """Listing albo strona sceny. Bez stalego proxy przechodzi na proxy sam, gdy
        Cloudflare da VPS-owi wyzwanie (`page_get`)."""
        return page_get(url, timeout=self._timeout, proxy=self._proxy)

    latest_pages: int | None = None
    """Ile pierwszych stron listingu jest naprawde ulozonych od najnowszych (None = caly).
    yesporn: tylko strona 1 (RSS), dalsze to losowe filmy z katalogu, wiec browse-latest
    ich nie bierze, a deep-crawl zawsze oznacza je jako backfill."""

    skipped: int = 0
    """Sceny pominiete celowo w biezacym przebiegu (`SceneSkipped` albo wlasna bramka
    scrapera, np. skroty porndoe). browse-latest zapisuje to w ingest_runs.errors."""

    # Trzy haki domyslnego crawl_page (listing HTML → strony scen). Scrapery z wlasnym
    # crawl_page (API, JSON, RSS) ich nie potrzebuja.
    def _listing_url(self, page: int) -> str:
        """URL listing page'a 'latest-vids' (page 1 = newest)."""
        raise NotImplementedError

    def _extract_scene_urls(self, listing_html: str) -> list[str]:
        """Lista absolutnych URL-i scen z listing HTML, w kolejności od najnowszej."""
        raise NotImplementedError

    def _parse_detail(self, scene_url: str, detail_html: str) -> RawScene | None:
        """Parsuj scene detail HTML → RawScene z metadata.

        Zwraca None gdy scena niedostępna / parse fail, caller pominie ten URL,
        nie aborti całe browse."""
        raise NotImplementedError

    def crawl_page(self, page: int) -> list[RawScene] | None:
        """Crawl JEDNEJ strony listingu → lista RawScene. Wspólne dla browse_latest
        (top-N) i deep_crawl (kursor). Zwraca:
          []      pusty listing albo 404 = koniec katalogu (caller: exhausted),
          [...], sceny z tej strony.
        Rzuca ListingUnavailable, gdy strony nie da sie przeczytac (patrz klasa). Stare
        nadpisania zwracaja jeszcze None przy bledzie pobrania, callerzy traktuja to tak samo.

        API-based subclasses (np. EpornerApiScraper) override'ują crawl_page bezpośrednio
        (call API zamiast listing→detail). HTML browse subclasses dostarczają
        _listing_url/_extract_scene_urls/_parse_detail i używają tej domyślnej impl.
        """
        url = self._listing_url(page)
        try:
            res = self._get_page(url)
        except Exception as e:
            raise ListingUnavailable(
                f"{self.sitetag} strona {page}: {type(e).__name__}: {e}"
            ) from e
        html = self._listing_text(res, page)
        urls = self._extract_scene_urls(html) if html is not None else []
        if not urls:
            return self._no_scene_links(page)

        log.info("%s browse page %d: %d scene URLs", self.sitetag, page, len(urls))
        out: list[RawScene] = []
        # Pobrania szczegolow, ktore padly (wyjatek, HTTP >= 400, strona wyzwania, blad
        # parsera). Gdy nic nie przeszlo, rozstrzyga `_page_scenes`.
        # naughtymachinima: exhausted na stronie 21 z ~1800 (2026-08-21, wykryte 10-15).
        failed = skipped = 0
        for scene_url in urls:
            try:
                res = self._get_page(scene_url)
                detail_html = res.text
            except Exception as e:
                log.info("%s detail fetch failed %s: %s", self.sitetag, scene_url, e)
                failed += 1
                continue
            if res.status_code >= 400 or is_challenge_page(detail_html):
                log.info("%s detail HTTP %s %s", self.sitetag, res.status_code, scene_url)
                failed += 1
                continue
            try:
                raw = self._parse_detail(scene_url, detail_html)
            except SceneSkipped as e:
                log.info("%s pomijam %s: %s", self.sitetag, scene_url, e)
                skipped += 1
                continue
            except Exception as e:
                log.warning("%s detail parse failed %s: %s", self.sitetag, scene_url, e)
                failed += 1
                continue
            if raw is not None:
                out.append(raw)
        return self._page_scenes(page, len(urls), out, failed, skipped)

    def _listing_text(self, res, page: int) -> str | None:
        """HTML strony listingu albo None, gdy to strona za koncem katalogu (404/410).
        Inny status niz 2xx i strona Cloudflare to blokada, nie koniec: ListingUnavailable."""
        if res.status_code in _END_STATUSES:
            return None
        if not 200 <= res.status_code < 300 or is_challenge_page(res.text):
            challenge = " (strona wyzwania)" if is_challenge_page(res.text) else ""
            raise ListingUnavailable(
                f"{self.sitetag} strona {page}: HTTP {res.status_code}{challenge}"
            )
        return res.text

    def _no_scene_links(self, page: int) -> list[RawScene]:
        """Strona bez linkow do scen. Dalej w katalogu to koniec, ale pusta strona 1 znaczy
        zmiane markupu albo blokade bez znanego znacznika: zywy serwis ma najnowsze filmy."""
        if page <= 1:
            raise ListingUnavailable(f"{self.sitetag} strona 1 bez linkow do scen (zmiana strony?)")
        return []

    def _page_scenes(
        self, page: int, links: int, out: list[RawScene], failed: int, skipped: int = 0
    ) -> list[RawScene]:
        """Wynik strony z `links` linkami: sceny, albo ListingUnavailable gdy nic nie przeszlo.
        Bledy pobran = dlawienie lub blokada (deep-crawl powtorzy strone); same odrzucenia
        przez parser = `rejected_only` (bramki jakosci albo zmiana szablonu strony sceny);
        same celowe pominiecia = `skipped_only`."""
        self.skipped += skipped
        if out:
            return out
        if failed:
            raise ListingUnavailable(
                f"{self.sitetag} strona {page}: {failed}/{links} scen nie pobranych"
            )
        if skipped and skipped == links:
            raise ListingUnavailable(
                f"{self.sitetag} strona {page}: {links} scen, wszystkie pominiete celowo",
                skipped_only=True,
            )
        raise ListingUnavailable(
            f"{self.sitetag} strona {page}: {links} scen, wszystkie odrzucone przez parser",
            rejected_only=True,
        )

    def latest_scenes(self, *, max_pages: int = 5) -> Iterator[RawScene]:
        """Iteruje sceny od najnowszych: page 1..max_pages (browse_latest forward-fill).
        Deep-crawl używa crawl_page() z kursorem osobno.

        [] = koniec listingu, stop. Blokada strony leci wyjatkiem dalej, wiec przebieg w
        ingest_runs konczy sie jako failed z powodem (watchdog listingu go widzi). Strona,
        na ktorej parser odrzucil wszystko, nie przerywa; dopiero gdy tak bylo ze wszystkimi.
        Strony z samymi celowo pominietymi scenami nie sa bledem nawet wtedy.
        """
        if self.latest_pages is not None:
            max_pages = min(max_pages, self.latest_pages)
        self.skipped = 0
        yielded = 0
        rejected: ListingUnavailable | None = None
        for page in range(1, max_pages + 1):
            try:
                scenes = self.crawl_page(page)
                if scenes is None:
                    raise ListingUnavailable(f"{self.sitetag} strona {page}: listing niedostepny")
            except ListingUnavailable as e:
                if e.rejected_only:
                    log.info("%s", e)
                    if not e.skipped_only:
                        rejected = e
                    continue
                if yielded:
                    # Najnowsze juz weszly, a dalsza strona bywa dlawiona: naughtymachinima pada
                    # zawsze na stronie 5, po ok. 120 pobraniach, i kazdy przebieg z 60 scenami
                    # szedl jako failed, z alarmem listingu (GOON-B5, 4.11.2026).
                    log.warning("%s, koncze przebieg po %d scenach", e, yielded)
                    break
                raise
            if not scenes:
                if page == 1 and not self.skipped:
                    # Zywy serwis ma na stronie 1 najnowsze filmy. Scrapery z wlasnym
                    # crawl_page oddaja [] takze po zlapanych bledach pobran (pornbusy,
                    # fullvideosporn: padly wszystkie strony scen), a to w ingest_runs
                    # wygladalo jak pusty listing bez powodu (3.11.2026).
                    raise ListingUnavailable(f"{self.sitetag} strona 1 bez scen")
                break
            yielded += len(scenes)
            yield from scenes
        if not yielded and rejected is not None:
            raise rejected

    # Stub `search()`, BaseDirectTubeScraper wymaga implementacji. Dla browse-only
    # tubes nie supportujemy performer-driven search; zwracamy pusty iterator. Tube'y
    # które chcą *oba* tryby mogą override'ować search() osobno.
    def search(
        self,
        query: str,
        *,
        page: int = 1,
        limit: int | None = None,
    ) -> Iterator[RawScene]:
        return iter(())


_META_RE_CACHE: dict[str, re.Pattern[str]] = {}


_PHASH_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


def compute_thumbnail_phash(thumbnail_url: str, *, referer: str | None = None, timeout: float = 15.0) -> str | None:
    """Download thumbnail + return 64-bit perceptual hash (16-char hex) lub None.

    Format pasuje do `SceneFingerprint.value` w DB (TPDB/StashDB importują ten sam
    8x8 phash). Resolver Path 3 `find_by_phash_within` matchuje Hamming ≤5 (default).
    """
    from PIL import Image
    import imagehash

    headers = {"User-Agent": _PHASH_UA}
    if referer:
        headers["Referer"] = referer
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as c:
            r = c.get(thumbnail_url, headers=headers)
            if r.status_code != 200 or not r.content:
                return None
            img = Image.open(io.BytesIO(r.content))
            # phash domyślnie hash_size=8 → 64-bit hash → 16 hex chars. Mode 'L' (greyscale)
            # robi to wewnętrznie, ale niektóre webp/animated mogą mieć multi-frame,
            # convert() bierze pierwszą klatkę, którą imagehash i tak zredukuje do grey.
            return str(imagehash.phash(img.convert("RGB")))
    except Exception as e:
        log.info("phash compute failed for %s: %s", thumbnail_url, e)
        return None


def phash_fingerprints(thumbnail_url: str | None, *, referer: str) -> list[RawFingerprint]:
    """Odciski sceny z miniatury: jeden phash albo pusta lista (brak miniatury lub hasha)."""
    if thumbnail_url and (ph := compute_thumbnail_phash(thumbnail_url, referer=referer)):
        return [RawFingerprint(kind="phash", value=ph)]
    return []


def clock_seconds(text: str | None) -> int | None:
    """`40:27` (MM:SS) albo `1:59:10` (H:MM:SS) w sekundach, spacje wokol liczb dozwolone
    (siska: `40 : 27`). None, gdy brak wartosci albo inny format."""
    if not text:
        return None
    try:
        nums = [int(p) for p in text.split(":")]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return None


def meta_content(html: str, *, property: str | None = None, name: str | None = None) -> str | None:
    """Wyciąga zawartość <meta property=X content=Y> lub <meta name=X content=Y>.

    Standardowy helper dla scraperów które używają OpenGraph / ya:ovs / itp.
    Cache compiled regex w module-scope dict (te same selectory powtarzają się).

    NB: separate patterns dla `"..."` i `'...'` content quote, wcześniej jeden
    `[^"\']*` regex tnął title po wewnętrznym apostrofie (np. `<meta content="She's So Insatiable">`
    → `She`, bug-report 2026-05-20). Teraz matchujemy dokładnie ten sam quote co opening.
    """
    key = f"prop:{property}" if property else f"name:{name}"
    if key not in _META_RE_CACHE:
        attr = "property" if property else "name"
        val = re.escape(property or name or "")
        # double-quoted content (HTML standard), preferred
        # Pattern: <meta property="X" content="...inner..." > , inner allows apostrophes
        _META_RE_CACHE[key] = re.compile(
            rf'<meta[^>]+{attr}=["\']{val}["\'][^>]*?content="([^"]*)"'
            rf'|<meta[^>]+{attr}=["\']{val}["\'][^>]*?content=\'([^\']*)\'',
            re.IGNORECASE,
        )
    m = _META_RE_CACHE[key].search(html)
    if not m:
        return None
    val = m.group(1) if m.group(1) is not None else m.group(2)
    return val.strip() if val else None
