"""BaseSearchScraper, shared search-page HTML scraping logika.

Wzorzec stosowany przez wszystkie tube'y discovery scrapers:
  1. Build search URL z `_search_url_template` (formatowane query+page).
  2. Fetch HTML curl_cffi.
  3. Match `_scene_url_re` (regex z grupą `url` lub group(1) jako scene URL,
     opcjonalnie `slug` lub `id` jako tytuł source).
  4. Filtruj wyniki po query tokens (slug musi zawierać ≥1 token z query),
     fuzzy search tube'ów często zwraca niezwiązane wyniki.
  5. Yield RawScene z `external_id=f"{sitetag}:{scene_url}"`.

Subclass override:
  - `sitetag: str`, np. "pornhubcom"
  - `_search_url_template: str`, z `{query}` i `{page}` placeholderami
  - `_scene_url_re: re.Pattern[str]`, regex z named group `url` (scene URL)
  - `_title_from_match(match) -> str`, opcjonalny override (default: derive z URL slug)
  - `_token_filter_text(match) -> str`, co testować na query tokens (default: cała URL)
"""
from __future__ import annotations

import logging
import re
import urllib.parse
from collections.abc import Iterator

from app.connectors.base import RawPerformer, RawPlaybackSource, RawScene
from app.connectors.direct_scrapers.base import BaseDirectTubeScraper
from app.extractors._fetch import page_get


# Image src extraction: matches src, data-src, data-original, data-lazy-src, data-lazy
# (lazy-load lib variants). Wymaga rozszerzenia obrazka żeby ograniczyć false positives
# (sprite icons, spinners), JPG/PNG/WEBP są ~ jedynymi formatami które tube'y używają
# dla scene thumbnails.
_IMG_SRC_RE = re.compile(
    r'<img[^>]+(?:src|data-src|data-original|data-lazy-src|data-lazy)=["\']'
    r'((?://|https?://)[^"\']+\.(?:jpg|jpeg|png|webp|gif)[^"\']*)',
    re.IGNORECASE,
)

log = logging.getLogger(__name__)


class BaseSearchScraper(BaseDirectTubeScraper):
    """Subclass dostarcza URL template + regex; reszta scraping flow shared.

    Domyślny user agent / headers wystarczą dla ~większości tubes; te które wymagają
    specyficznych (np. CF protected) override'ują `_search_headers()` lub fetch całość.
    """

    #: Format URL search page'a, z `{query}` (quote_plus'ed) + `{page}` (int).
    _search_url_template: str = ""

    #: Regex matchujący scene URL w search HTML. Wymagana grupa `url` (full scene URL),
    #: opcjonalna grupa `slug` (do title derivation gdy dostępny w URL).
    _scene_url_re: re.Pattern[str] = re.compile(r"$^")  # placeholder, subclass override

    #: Minimalna długość tokena query do filtrowania wyników (krótsze ignorujemy żeby
    #: nie matchowały niezwiązanych slugów).
    _query_token_min_len: int = 3

    #: Search HTTP timeout.
    _timeout: float = 30.0

    #: Slugi do odrzucenia (URL-e nawigacyjne / footer linki które matchują regex
    #: ale nie są scenami). Przydatne dla WordPress-like tubes gdzie scene URL
    #: pattern (`<host>/<slug>/`) zbiega się z `/categories/`, `/actors/` itp.
    _nav_slug_blacklist: frozenset[str] = frozenset({
        "actors", "actor", "actress", "categories", "category", "tags", "tag",
        "feed", "dmca", "contact-us", "contact", "comments", "wp-content",
        "wp-admin", "wp-includes", "wp-login.php", "page", "?filter", "?s",
        "about", "about-us", "privacy", "privacy-policy", "tos", "terms",
        "2257", "18-u-s-c-2257", "sitemap", "sitemap.xml",
    })

    #: Window (chars) wokół scene URL match, w którym szukamy `<img>` jako thumbnail.
    #: WordPress-like tubes mają thumb w `<a href="..."><img src="...thumb.jpg"></a>`,
    #: ±800 chars łapie ten pattern niezawodnie.
    _thumbnail_window: int = 800

    def _scene_url_from_match(self, m: re.Match[str]) -> str:
        """Domyślnie group(1), subclass override gdy regex używa named groups inaczej."""
        try:
            return m.group("url")
        except IndexError:
            return m.group(1)

    def _slug_from_match(self, m: re.Match[str], scene_url: str) -> str:
        """Slug do filtrowania query tokens + derivation tytułu. Default: ostatni segment URL.

        Subclass override gdy regex daje explicit named group `slug`.
        """
        if "slug" in m.groupdict():
            slug = m.group("slug")
            if slug:
                return slug
        # Fallback: parsuj URL
        path = urllib.parse.urlparse(scene_url).path.rstrip("/")
        return path.split("/")[-1] if path else ""

    def _title_from_slug(self, slug: str) -> str:
        return slug.replace("_", " ").replace("-", " ").strip()

    def _format_query_for_url(self, query: str) -> str:
        """Default: URL-encode (spaces → `+`). Subclass override gdy tube wymaga
        innego formatu, np. KVS-style sites użyją slug (spaces → `-`).
        """
        return urllib.parse.quote_plus(query.strip())

    def _thumbnail_map(self, listing_html: str) -> dict[str, str]:
        """Opcjonalny hak: mapa scene_url -> thumbnail_url z calej strony wynikow.

        Domyslnie pusta i wtedy dziala szukanie `<img>` w oknie wokol linku. Tuby,
        ktore renderuja karty z JSON-a (xhamster: `window.initials` z `pageURL` i
        `thumbURL`), maja miniature dla KAZDEJ karty w jednym miejscu, a okno tekstu
        gubilo polowe (54% zrodel xhamster bez miniatury, zgloszenie 8ec9dc96)."""
        return {}

    @staticmethod
    def _slug_matches_query(slug_lower: str, query: str) -> bool:
        """Czy slug zawiera nazwę z query jako spójną frazę, z granicami słowa.

        Człony rozdzielamy dowolnym niealfanumerycznym separatorem (tube używa `-`,
        `_` albo skleja), a po bokach wymagamy granicy, żeby „tiffany" nie łapało się
        w „stiffany". Człony krótsze niż `_query_token_min_len` pomijamy przy budowie
        frazy (np. „Mia Li"), inaczej wypadłyby wszystkie sceny tej osoby.
        """
        words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]
        toks = [
            re.escape(tok)
            for tok in words
            if len(tok) >= BaseSearchScraper._query_token_min_len
        ]
        if toks and len(toks) < len(words):
            # Krotki czlon ("MJ Bangs", "Sara V", "Mia Li") musi stac w slugu razem z reszta.
            # Pominiety zostawial samo pospolite slowo: "MJ Bangs" i "Pf Bangs" trafialy w
            # "...-milf-bangs-her-sons-tutor", "Sara V" i "Sarah Z" w kazda "Sarah" (zgloszenie
            # a6bc7e09, 2026-11-09). hqporner mial na to wlasna lata (bramka krotkich nazw).
            toks = [re.escape(w) for w in words]
        if not toks:
            # Nazwa z samych krotkich czlonow ("Wa A", "Al B", "T P", "L A S") nie ma czego
            # szukac w slugu. Kiedys zwracalismy tu True, wiec performer-driven doklejal
            # takiego wykonawce do KAZDEGO wyniku wyszukiwarki tuba: "Wa A" 498 scen,
            # "Al B" 485, "T P" 344 (zgloszenie 0982b000, 2026-09-24). Lepiej nic.
            return False
        phrase = r"[^a-z0-9]*".join(toks)
        # Dozwolone końcowe „s": slug gubi apostrof, więc dzierżawcze „TiffaniTime's"
        # zapisuje jako „tiffanitimes". Nie luzuje to bramki, bo przed tym „s" i tak
        # musi stać cała fraza (samo „first-times" nadal nie przejdzie dla „Tiffani Time").
        return re.search(rf"(?<![a-z0-9]){phrase}s?(?![a-z0-9])", slug_lower) is not None

    def search(
        self,
        query: str,
        *,
        page: int = 1,
        limit: int | None = None,
    ) -> Iterator[RawScene]:
        if not self._search_url_template:
            raise NotImplementedError(f"{type(self).__name__}._search_url_template not set")

        q = self._format_query_for_url(query)
        url = self._search_url_template.format(query=q, page=page)

        try:
            r = page_get(url, timeout=self._timeout)
        except Exception as e:
            log.warning("%s search fetch failed: %s", self.sitetag, e)
            return
        if r.status_code != 200:
            log.debug("%s search %s status=%d", self.sitetag, url, r.status_code)
            return

        seen: set[str] = set()
        try:
            thumb_map = self._thumbnail_map(r.text)
        except Exception as e:  # noqa: BLE001
            log.debug("%s thumbnail map failed: %s", self.sitetag, e)
            thumb_map = {}
        yielded = 0
        for m in self._scene_url_re.finditer(r.text):
            scene_url = self._scene_url_from_match(m).strip()
            if scene_url.startswith("//"):
                scene_url = "https:" + scene_url
            elif scene_url.startswith("/"):
                # Relative URL, prefix host z search URL.
                base = urllib.parse.urlparse(url)
                scene_url = f"{base.scheme}://{base.netloc}{scene_url}"
            if scene_url in seen:
                continue
            seen.add(scene_url)

            slug = self._slug_from_match(m, scene_url)
            slug_lower = slug.lower()
            if slug_lower in self._nav_slug_blacklist:
                continue
            # Slug musi zawierać CAŁE nazwisko jako SPÓJNĄ FRAZĘ, nie luźno rozrzucone
            # tokeny. Historia tej linijki to trzy poziomy:
            #
            #   1. `any(tok in slug)` — scena z „ava-devine" dostawała Ava Koxxx.
            #   2. `all(tok in slug)` — lepiej, ale to wciąż test PODCIĄGU na luźnych
            #      tokenach, więc przy „Tiffani Time" przechodziło wszystko, co miało
            #      gdziekolwiek „time" (first-time, adult-time, multiple-times) plus
            #      cokolwiek zawierającego „tiffani". Przy „Tiffany Time" dochodziło
            #      jeszcze „tiffany" ⊂ „s-tiffany-love". Zgłoszenie 2026-08-13: strona
            #      Tiffani Time pełna scen o Tiffany Tatum, Tiffani Madison i Victorii.
            #   3. (tu) fraza: „tiffani-time" musi wystąpić w slugu jako ciąg, z dowolnym
            #      separatorem między członami i granicą słowa po bokach.
            #
            # To ma znaczenie, bo `all_performers` niżej dokleja szukanego performera
            # BEZWARUNKOWO do każdej sceny, która tu przejdzie. Ten warunek jest jedyną
            # bramką między wyszukiwarką tuba (dopasowuje rozmyto) a obsadą w bazie.
            if not self._slug_matches_query(slug_lower, query):
                continue

            title = self._title_from_slug(slug)

            # Thumbnail: search ±N chars around scene_url match for nearest <img src=>.
            # Większość tubes ma `<a href="<scene>"><img src="<thumb>"></a>` lub flat
            # `<img src=><a href=>`, window 800 obejmuje oba.
            window_start = max(0, m.start() - self._thumbnail_window)
            window_end = min(len(r.text), m.end() + self._thumbnail_window)
            window_html = r.text[window_start:window_end]
            thumb_url: str | None = thumb_map.get(scene_url)
            img_m = None if thumb_url else _IMG_SRC_RE.search(window_html)
            if img_m:
                thumb_url = img_m.group(1).strip()
                if thumb_url.startswith("//"):
                    thumb_url = "https:" + thumb_url
                elif thumb_url.startswith("/"):
                    base = urllib.parse.urlparse(url)
                    thumb_url = f"{base.scheme}://{base.netloc}{thumb_url}"

            yield RawScene(
                external_id=f"{self.sitetag}:{scene_url}",
                title=title,
                url=scene_url,
                playback_sources=[
                    RawPlaybackSource(
                        origin=f"tube:{self.sitetag}",
                        page_url=scene_url,
                        thumbnail_url=thumb_url,
                    )
                ],
                performers=[RawPerformer(name=query.strip())],
                raw={
                    "source": f"direct_scraper:{self.sitetag}",
                    "query": query,
                    "page": page,
                    "url": scene_url,
                    "search_url": url,
                    "thumbnail_url": thumb_url,
                },
            )
            yielded += 1
            if limit is not None and yielded >= limit:
                return
