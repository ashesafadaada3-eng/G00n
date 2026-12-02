"""Universal duration extractor for tube pages.

Direct scrapery (xvideos, xnxx, youporn, porntrex, …) są search-only, pobierają
listing i wycioskują tylko URL + slug-as-title. Duration pojawia się dopiero na
detail page i jest dostępne w jednym z patternów:

1. **OpenGraph numeric** (youporn, redtube, eporner):
   `<meta property="og:video:duration" content="992">`, sekundy.
2. **OpenGraph ISO 8601** (rzadkie):
   `<meta property="og:video:duration" content="PT16M32S">`.
3. **Schema.org VideoObject LD-JSON** (xvideos, xnxx, KVS-based):
   `"duration": "PT00H07M10S"` w JSON-LD `<script type="application/ld+json">`.
4. **itemprop microdata** (sxyland, 0dayxx, niektóre WordPress):
   `<meta itemprop="duration" content="P0DT0H21M13S">`, ISO 8601 z opcjonalnym
   `P<days>D` prefix + opcjonalnym `T` blokiem HMS.

Funkcja zwraca pierwszy znaleziony match jako int seconds, lub None.
"""
from __future__ import annotations

import re

from app.normalize.jsonld import iso_duration

_OG_DURATION_RE = re.compile(
    r'<meta\s+property="(?:og:(?:video:)?|video:)duration"\s+content="([^"]+)"',
    re.IGNORECASE,
)
_LD_DURATION_RE = re.compile(r'"duration"\s*:\s*"(P[0-9DTHMS]+)"', re.IGNORECASE)
_ITEMPROP_DURATION_RE = re.compile(
    r'itemprop="duration"[^>]*content="([^"]+)"', re.IGNORECASE
)
# Hqporner-style meta description: "Video duration is 6min 55sec" lub "1h 23min 5sec".
# Generic, pasuje też do innych tube'ów które dorzucają w meta opis duration prozą.
_META_DESC_DURATION_RE = re.compile(
    r'(?:duration\s+is\s+|<meta\s+name="description"\s+content="[^"]*duration\s+is\s+)'
    r'(?:(\d+)\s*h(?:our)?s?)?\s*(?:(\d+)\s*min)?\s*(?:(\d+)\s*sec)?',
    re.IGNORECASE,
)


def extract_duration_sec(html: str) -> int | None:
    """Zwraca duration w sekundach lub None gdy żaden wzorzec nie pasuje.

    Kolejność: OG numeric → OG ISO → LD-JSON ISO → itemprop ISO. Pierwsze pasujące
    z `total > 0` wygrywa.
    """
    if not html:
        return None

    if (m := _OG_DURATION_RE.search(html)):
        v = m.group(1).strip()
        if v.isdigit():
            n = int(v)
            if n > 0:
                return n
        if v.upper().startswith("P") and (parsed := iso_duration(v)) is not None:
            return parsed

    if (m := _LD_DURATION_RE.search(html)):
        if (parsed := iso_duration(m.group(1))) is not None:
            return parsed

    if (m := _ITEMPROP_DURATION_RE.search(html)):
        v = m.group(1).strip()
        if v.upper().startswith("P") and (parsed := iso_duration(v)) is not None:
            return parsed

    # Hqporner: "Video duration is 6min 55sec" w meta description.
    if (m := _META_DESC_DURATION_RE.search(html)):
        h, mi, s = (int(g) if g else 0 for g in m.groups())
        total = h * 3600 + mi * 60 + s
        if total > 0:
            return total

    return None


# --- Wzorce punktowe, per origin --------------------------------------------------
#
# `extract_duration_sec` jest generyczny i tym samym łatwowierny. Na stronach, które
# wypisują długości filmów z paska "powiązane", trafia w cudzą wartość, a na porntreksie
# w `duration: '5'` reklamy. Backfill katalogu (`app/scheduler/duration_backfill.py`)
# używa więc wyłącznie wzorców z potwierdzoną, punktową kotwicą.

# xhamster trzyma prawdziwą długość w `videoEntity`, obok id zgodnego z URL-em. Sprawdzone
# 2026-08-20: dla `.../macy-gray-i-try-pmv-10506445` videoEntity daje 240 s, a naiwne
# szukanie najbliższego `"duration"` dawało 198 s z filmu obok.
# Pola obiektu bierzemy do pierwszego zagniezdzonego nawiasu (id i duration sa na poczatku).
# Wzorzec do zamykajacego "}" w 600 znakach przestal pasowac 18.11.2026, gdy obiekt urosl
# (pierwszy "}" po ok. 1200 znakach), i kazda nowa scena xhamster zostawala bez dlugosci.
_XH_ENTITY_RE = re.compile(r'"videoEntity"\s*:\s*\{(?P<body>[^{}]{0,3000})')
_XH_ID_RE = re.compile(r'"id"\s*:\s*(\d+)')
_XH_DUR_RE = re.compile(r'"duration"\s*:\s*(\d+)')
# id filmu jest na końcu sluga: `/videos/<slug>-<id>`.
_XH_URL_ID_RE = re.compile(r"-(\d{4,})(?:[/?#]|$)")

# Górna granica zdrowego rozsądku: 6 h. Wyżej to prawie na pewno zła wartość
# (sklejony live albo pomyłka jednostek), a długość idzie potem do dedupu.
_MAX_SANE_DURATION_SEC = 6 * 3600


def _extract_xhamster(html: str, page_url: str) -> int | None:
    want = _XH_URL_ID_RE.search(page_url)
    for m in _XH_ENTITY_RE.finditer(html):
        body = m.group("body")
        vid = _XH_ID_RE.search(body)
        dur = _XH_DUR_RE.search(body)
        if not dur:
            continue
        # Bez zgodności id wolimy nie zapisać nic, niż zapisać długość obcego filmu.
        if want and vid and vid.group(1) != want.group(1):
            continue
        n = int(dur.group(1))
        if 0 < n <= _MAX_SANE_DURATION_SEC:
            return n
    return None


def _extract_ldjson_only(html: str, page_url: str) -> int | None:
    """xvideos i xnxx: `VideoObject` z ISO 8601. Sprawdzone 5/5 na losowej próbce."""
    if (m := _LD_DURATION_RE.search(html)) and (
        parsed := iso_duration(m.group(1))
    ) is not None:
        if 0 < parsed <= _MAX_SANE_DURATION_SEC:
            return parsed
    return None


def _extract_itemprop_only(html: str, page_url: str) -> int | None:
    """mypornerleak: `<meta itemprop="duration" content="P0DT0H12M13S">` w <head> to
    dlugosc TEJ sceny; karty powiazane maja tylko `<span class="duration">40:33</span>`,
    ktorych tu nie czytamy. Sprawdzone 2026-10-14 na stronach z nowego listingu REST
    (ingest przez wp-json nie niesie dlugosci, stad 76 tys. scen bez niej)."""
    if (m := _ITEMPROP_DURATION_RE.search(html)):
        v = m.group(1).strip()
        if v.upper().startswith("P") and (parsed := iso_duration(v)) is not None:
            if 0 < parsed <= _MAX_SANE_DURATION_SEC:
                return parsed
    return None


def _extract_meta_description(html: str, page_url: str) -> int | None:
    """hqporner: "Video duration is 1h 23min 5sec" w meta description tej strony. Listing
    gubil godziny, wiec sceny ponad godzine mialy NULL (460 zywych 2.11.2026); proba 6 stron
    dala 2h 11min, 1h 27min, 1h 1min i krotsze, jedna bez dlugosci w opisie."""
    if (m := _META_DESC_DURATION_RE.search(html)):
        h, mi, s = (int(g) if g else 0 for g in m.groups())
        total = h * 3600 + mi * 60 + s
        if 0 < total <= _MAX_SANE_DURATION_SEC:
            return total
    return None


_DOOD_FILE_RE = re.compile(r"https?://(?:www\.)?(?:playmogo\.com|dood\.[a-z]{2,6})/d/[a-z0-9]+", re.IGNORECASE)
_DOOD_LENGTH_RE = re.compile(r'class="length">\s*(?:<i[^>]*></i>\s*)?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*</div>')


def dood_file_length(html: str) -> int | None:
    """Dlugosc ze strony pliku DoodStream (/d/<id>). 0:00 maja pliki bez policzonej dlugosci
    (10 z 28 w probce 3.11.2026), to brak danych, a nie zerowy film."""
    m = _DOOD_LENGTH_RE.search(html or "")
    if not m:
        return None
    a, b, c = m.groups()
    sec = int(a) * 3600 + int(b) * 60 + int(c) if c else int(a) * 60 + int(b)
    return sec if sec >= 60 else None


def _extract_xmoviesforyou(html: str, page_url: str) -> int | None:
    """Wpis xmoviesforyou nie podaje dlugosci, ale linkuje plik na playmogo lub dood.to, a tam
    jest. Sprawdzone 3.11.2026 na scenach o znanej dlugosci: 17 z 18 co do 5 s, jedna o 36 s.
    Jedyny resolver z drugim pobraniem. Bez dlugosci scena nie wchodzi do feedu (prog 60 s)."""
    from app.extractors._fetch import page_get

    m = _DOOD_FILE_RE.search(html or "")
    if not m:
        return None
    r = page_get(m.group(0), timeout=20.0, follow_redirects=True)
    return dood_file_length(r.text) if r.status_code < 400 else None


# Odtwarzacz osadzony we wpisie. W JSON-ie strony adres bywa z ukosnikami `\\/`, stad replace.
# lplaygo.com: ten sam odtwarzacz co lulu; od 17.11.2026 jedyny hoster na latestpornvideo
# (73-91% nowych scen bez dlugosci, watchdog GOON-BQ).
# 74k.io (xtapes): ten sam spakowany JWPlayer z `duration`; 1922 s wobec 1923 s w bazie
# (22.11.2026), a wpisy z samym 74k.io nie mialy dlugosci wcale.
_LULU_EMBED_RE = re.compile(
    r"https?://(?:www\.)?(?:(?:lulu[a-z0-9]*|lplaygo)\.[a-z]{2,6}|74k\.io)/e/[a-z0-9]+", re.IGNORECASE
)
_DOOD_EMBED_RE = re.compile(
    r"https?://(?:www\.)?(?:playmogo\.com|dood\.[a-z]{2,6})/[ed]/[a-z0-9]+", re.IGNORECASE
)
_PACKED_DURATION_RE = re.compile(r"""\bduration["']?\s*[:=]\s*["']?(\d{2,6})""")


def embedded_hoster_length(html: str, page_url: str) -> int | None:
    """Dlugosc ze strony hostera osadzonego we wpisie, gdy sam wpis jej nie podaje.

    luluvdo i pokrewne: `duration` w spakowanym ustawieniu odtwarzacza (5 z 5 co do sekundy na
    latestpornvideo, 5.11.2026). playmogo i dood: strona pliku `/d/<id>`, patrz `dood_file_length`.
    hgcloud nic nie daje, jego strona to sam skrypt ladujacy (0 z 32), wiec go nie pobieramy.
    """
    from app.extractors._fetch import page_get
    from app.extractors.hoster import unpack_packer

    body = (html or "").replace("\\/", "/")
    if m := _LULU_EMBED_RE.search(body):
        from app.extractors.lulu import live_lulu_url

        # Martwa domena (luluvdo, luluvid, lulust) to ten sam plik pod zywa (lulu.py).
        r = page_get(
            live_lulu_url(m.group(0)), timeout=20.0, follow_redirects=True, headers={"Referer": page_url}
        )
        if r.status_code >= 400:
            return None
        d = _PACKED_DURATION_RE.search(unpack_packer(r.text) or r.text)
        sec = int(d.group(1)) if d else 0
        return sec if 60 <= sec <= _MAX_SANE_DURATION_SEC else None
    if m := _DOOD_EMBED_RE.search(body):
        r = page_get(m.group(0).replace("/e/", "/d/"), timeout=20.0, follow_redirects=True)
        return dood_file_length(r.text) if r.status_code < 400 else None
    return None


def _extract_porndish(html: str, page_url: str) -> int | None:
    """Cache porndish potrafi oddac cudzy wpis, a z nim dlugosc obcego filmu."""
    from app.extractors.tubes.porndish import is_foreign_post

    return None if is_foreign_post(html, page_url) else embedded_hoster_length(html, page_url)


_IFRAME_SRC_RE = re.compile(r'<iframe[^>]+src="([^"]+)"', re.IGNORECASE)


def xtapes_length(html: str, page_url: str) -> int | None:
    """xtapes: dlugosc z odtwarzacza vplayer (38x, 65s), a gdy go nie ma, z 74k.io.

    Import bral ja tylko z vplayera, wiec wpisy z samym 74k.io zostawaly bez dlugosci, czyli
    poza feedem (22.11.2026: 107 z 419 scen z tygodnia od 9.11)."""
    from app.extractors.hosters import vplayer

    frames = list(dict.fromkeys(_IFRAME_SRC_RE.findall(html or "")))
    for f in [f for f in frames if vplayer.matches(f)][:2]:
        if d := vplayer.duration_sec(f, timeout=20.0):
            return d
    return embedded_hoster_length(html, page_url)


#: Origin → wzorzec. Dopisuj TYLKO to, co sprawdziłeś na próbce prawdziwych stron;
#: porntrex celowo tu nie ma, patrz `app/models/duration_backfill_queue.py`.
#: perverzija: ingest z wp-json nie ma dlugosci, strona ma JSON-LD VideoObject
#: `"duration":"PT73M2S"` (2026-10-14, 21 tys. scen bez dlugosci).
#: youporn: scraper wyszukiwania nie niesie dlugosci (browse bierze ja z tego samego JSON-LD),
#: 26 tys. scen bez niej 22.11.2026 (watchdog GOON-B4). Proba 6 stron z VPS: 6 z 6 zgodne
#: z `video:duration` i z baza. Drugie `"duration":"304"` na stronie to przycisk nastepnego
#: filmu, bez `PT`, wiec go nie lapiemy.
ORIGIN_DURATION_RESOLVERS = {
    "tube:latestpornvideocom": embedded_hoster_length,
    "tube:porndishcom": _extract_porndish,
    "tube:xmoviesforyoucom": _extract_xmoviesforyou,
    "tube:xhamstercom": _extract_xhamster,
    "tube:xvideoscom": _extract_ldjson_only,
    "tube:xnxxcom": _extract_ldjson_only,
    "tube:perverzijacom": _extract_ldjson_only,
    "tube:youporncom": _extract_ldjson_only,
    "tube:mypornerleakcom": _extract_itemprop_only,
    "tube:hqpornercom": _extract_meta_description,
    "tube:xtapes": xtapes_length,
}


def extract_duration_for_origin(origin: str, html: str, page_url: str) -> int | None:
    """Długość dla originu z potwierdzonym wzorcem; None gdy origin nieobsługiwany."""
    fn = ORIGIN_DURATION_RESOLVERS.get(origin)
    return fn(html, page_url) if fn else None
