"""Współdzielony resolver dla KVS (kt_player) tube'ów z `function/0/` + `license_code`.

Wzorzec (yespornvip, pornditt, ..., wszystkie KVS na tym samym silniku):
  flashvars: `video_url` / `video_alt_url` / `video_alt_url2` = `function/0/https://<host>/
  get_file/<srv>/<HASH>/.../<id>.mp4/` (480/720/1080p) + `license_code: '$...'`.
  kt_player dekoduje HASH (permutacja pierwszych 32 znaków algorytmem license_code,
  algo zgodny z yt-dlp KVS `_kvs_get_real_url`, zweryfikowany 2026-05-31 że odtwarza
  output kt_player).

Zdekodowany `get_file` 302-redirectuje do CDN (cdn5.yesporn.vip / twa.tgprn.com / ...)
który serwuje wideo (206). Finalny URL jest **time-bound signed, NIE IP/cookie-bound**,
portable cross-IP. get_file token jest session-bound, więc 302 MUSI być rozwiązany w tej
samej sesji curl_cffi co fetch strony. Oddajemy finalny portable CDN url per jakość →
mobile gra direct natywnie, multi-quality, zero WebView/reklam/proxy.

Dlaczego server-side (nie WebView): WebView ładuje ad-heavy stronę + VAST preroll, a
scrape łapie reklamę zamiast contentu. Direct get_file→CDN omija player/reklamę.
"""
from __future__ import annotations

import logging
import re
import time
import urllib.parse as _up

from app.extractors._fetch import fetch_tube_html, open_page_session
from app.extractors._models import HosterDead, StreamSource, TubePageError

log = logging.getLogger(__name__)

# Łapie OBA formaty flashvars:
#  - `function/0/https://.../get_file/<HASH>/...` (yespornvip/pornditt/freshporno,
#    zakodowany, dekodowany przez real_url)
#  - `https://.../get_file/...` (porn00, już zdekodowany plain get_file; real_url
#    przepuszcza go bez zmian)
# W obu przypadkach finał to get_file → 302 → CDN (follow in-session).
_URL_RE = re.compile(
    r"(video(?:_alt)?_url\d*)\s*:\s*[\"']"
    r"(function/0/[^\"']+|https?://[^\"']*?/get_file/[^\"']*)[\"']",
    re.IGNORECASE,
)
_TEXT_RE = re.compile(
    r"(video(?:_alt)?_url\d*)_text\s*:\s*[\"']([^\"']*)[\"']",
    re.IGNORECASE,
)
_LICENSE_RE = re.compile(r"license_code\s*:\s*[\"'](\$[^\"']+)[\"']", re.IGNORECASE)
# Jawny get_file bez function/0 (porntrex, watchporn).
_PLAIN_URL_RE = re.compile(
    r"(video(?:_alt)?_url\d*)\s*:\s*'(https?://[^']+/get_file/[^']+)'",
    re.IGNORECASE,
)
# Usuniety film: 200 z komunikatem zamiast playera. Bez tego zrodlo nigdy nie bylo
# oznaczane jako martwe (zgloszenie 75dbf53e).
_DEAD_RE = re.compile(
    r"this video (?:was|has been) deleted|video (?:was|has been) removed"
    r"|no longer available|video is unavailable",
    re.IGNORECASE,
)
# Komunikat liczy sie tylko w miejscu playera: porntrex wstawia wtedy
# `<div class="no-player">` z "Sorry, this video was deleted per copyright owner request".
# Reszta strony (komentarze, tytuly podobnych) potrafi zawierac te same slowa. Klasa
# `.no-player{` jest tez w CSS kazdej strony, stad szukanie samego tagu div.
_NO_PLAYER_RE = re.compile(
    r"<div[^>]*\bclass=[\"'][^\"']*\bno-player\b[^>]*>((?:(?!</div>).){0,1500})",
    re.IGNORECASE | re.DOTALL,
)

_HASH_LENGTH = 32

# get_file prowadzi na strone HTML zamiast pliku. freshporno tak podmienia filmy Reality
# Kings: jedyna jakosc to przekierowanie na kanal RK w youporn (2.11.2026), a backend
# oddawal to jako mp4.
_PROMO = "promo"

# get_file 302-follow timeout. Zdrowy CDN odpowiada <1s; gdy wideo zostało usunięte
# z CDN (strona istnieje, ale get_file stalluje) request wisi do timeoutu. Trzymamy
# go NISKO i osobno od page-fetch timeoutu, bug 6ec1960e 2026-06-02: yesporn.vip
# przeszedł na cdn4/remote_control.php i dla martwych scen wszystkie 3 jakości
# wisiały po 60s = 180s → mobile "resolving w nieskończoność".
_GETFILE_TIMEOUT = 10.0


def _license_token(license_code: str) -> list[int]:
    license_code = license_code.replace("$", "")
    license_values = [int(c) for c in license_code]
    modlicense = license_code.replace("0", "1")
    center = len(modlicense) // 2
    modlicense = str(4 * abs(int(modlicense[:center + 1]) - int(modlicense[center:])))[:center + 1]
    return [
        (license_values[index + offset] + current) % 10
        for index, current in enumerate(int(c) for c in modlicense)
        for offset in range(4)
    ]


def real_url(video_url: str, license_code: str) -> str:
    """Dekoduje `function/0/...get_file/N/<HASH>/...` permutując pierwsze 32 znaki HASH."""
    if not video_url.startswith("function/0/"):
        return video_url
    parsed = _up.urlparse(video_url[len("function/0/"):])
    lt = _license_token(license_code)
    parts = parsed.path.split("/")
    h = parts[3][:_HASH_LENGTH]
    idx = list(range(_HASH_LENGTH))
    acc = 0
    for src in reversed(range(_HASH_LENGTH)):
        acc += lt[src]
        dest = (src + acc) % _HASH_LENGTH
        idx[src], idx[dest] = idx[dest], idx[src]
    parts[3] = "".join(h[i] for i in idx) + parts[3][_HASH_LENGTH:]
    return _up.urlunparse(parsed._replace(path="/".join(parts)))


def _quality_rank(label: str | None) -> int:
    if not label:
        return -1
    m = re.search(r"(\d{3,4})\s*p", label, re.IGNORECASE)
    return int(m.group(1)) if m else -1


def _resolve_get_file(
    session, base_url: str, get_file_url: str, timeout: float, label: str = "kvs"
) -> str | None:
    """get_file → 302 → finalny adres CDN, w sesji, ktora pobrala strone. `?rnd=` jak
    kt_player; stream i Range, zeby nie sciagac calego pliku."""
    sep = "&" if "?" in get_file_url else "?"
    url = f"{get_file_url}{sep}rnd={int(time.time() * 1000)}"
    try:
        r = session.get(
            url, timeout=timeout, allow_redirects=True, stream=True,
            headers={"Referer": base_url + "/", "Range": "bytes=0-1"},
        )
        final = str(r.url)
        status = r.status_code
        ctype = r.headers.get("content-type") or ""
        r.close()
    except Exception as e:
        log.info("%s: get_file resolve failed (%s): %s", label, get_file_url[:60], e)
        return None
    if status >= 400 or "/get_file/" in final:
        log.info("%s: get_file resolve bad status=%s final=%s", label, status, final[:70])
        return None
    if ctype.startswith("text/html"):
        log.info("%s: get_file prowadzi na strone %s", label, final[:70])
        return _PROMO
    return final


def _get_file_location(
    session, base_url: str, get_file_url: str, timeout: float, label: str
) -> str | None:
    """Adres CDN z przekierowania get_file, bez wchodzenia na CDN. Pierwszy bajt z zimnego
    CDN porntrex to 10-20 s na kazda jakosc (302 sam 0,1 s, 2.11.2026), a telefon i tak
    gra jedna jakosc, czesto z innego wezla. Skoki na kolejny get_file (np. www) idziemy
    dalej, pierwszy adres poza get_file oddajemy. `timeout` to budzet na wszystkie skoki
    razem, nie na kazdy (przeglad kodu 2.11.2026)."""
    sep = "&" if "?" in get_file_url else "?"
    url = f"{get_file_url}{sep}rnd={int(time.time() * 1000)}"
    deadline = time.monotonic() + timeout
    for _ in range(4):
        remaining = deadline - time.monotonic()
        if remaining <= 0.5:
            log.info("%s: get_file bez odpowiedzi w %.0f s (%s)", label, timeout, get_file_url[:60])
            return None
        try:
            r = session.get(
                url, timeout=remaining, allow_redirects=False, stream=True,
                headers={"Referer": base_url + "/", "Range": "bytes=0-1"},
            )
            status, loc = r.status_code, r.headers.get("location")
            r.close()
        except Exception as e:
            log.info("%s: get_file resolve failed (%s): %s", label, get_file_url[:60], e)
            return None
        if status not in (301, 302, 303, 307, 308) or not loc:
            log.info("%s: get_file bez przekierowania status=%s %s", label, status, url[:70])
            return None
        url = _up.urljoin(url, loc)
        if "/get_file/" not in url:
            return url
    return None


def resolve_kvs(page_url: str, *, base_url: str, timeout: float = 60.0) -> list[StreamSource] | None:
    """Fetch KVS page → decode function/0 get_file (per jakość) → follow 302 → portable CDN.

    Zwraca StreamSource'y posortowane malejąco po jakości, lub None gdy nic nie wyszło.
    base_url: scheme+host hosta (np. 'https://yesporn.vip'), do Referera i logów.
    """
    session, status, html = open_page_session(page_url, timeout=timeout, label="kvs")
    if not status:
        return None
    if status in (404, 410):
        # Usuniety film: TubePageError -> API oznacza zrodlo martwe (410). Wczesniej
        # zwracalismy None = "chwilowy blad" (503) bez konca: ok. polowa z 39 tys. zrodel
        # yespornvip to strony 404, pokazywane jako zywe (zgloszenie 5e81eb76, 2026-10-15).
        raise TubePageError(status, page_url)
    if not html:
        log.info("kvs: empty page %s", page_url)
        return None

    licm = _LICENSE_RE.search(html)
    if not licm:
        log.info("kvs: no license_code on %s", page_url)
        return None
    license_code = licm.group(1)

    quality_by_var = {m.group(1).lower(): m.group(2).strip() for m in _TEXT_RE.finditer(html)}

    # get_file timeout NISKI (osobny od page-fetch) + early-break: gdy 2 pierwsze
    # jakości nie rozwiążą się (przy 0 dotychczasowych wyników) scena jest martwa na
    # CDN, nie ma sensu czekać na trzecią (oszczędza kolejne _GETFILE_TIMEOUT).
    gf_timeout = min(timeout, _GETFILE_TIMEOUT)
    seen_dec: set[str] = set()
    result: list[StreamSource] = []
    fails = promo = 0
    for m in _URL_RE.finditer(html):
        var_name = m.group(1).lower()
        decoded = real_url(m.group(2), license_code)
        if decoded in seen_dec:
            continue
        seen_dec.add(decoded)
        final = _resolve_get_file(session, base_url, decoded, gf_timeout)
        if final == _PROMO:
            promo += 1
            continue
        if not final:
            fails += 1
            if fails >= 2 and not result:
                log.info("kvs: %d get_file fails, 0 results — martwa scena? %s", fails, page_url)
                break
            continue
        result.append(
            StreamSource(
                link=final,
                type="mp4",
                quality=quality_by_var.get(var_name) or None,
                referer=base_url + "/",
                raw={"mobile_direct_ok": True},
            )
        )

    # Martwe tylko, gdy KAZDA jakosc prowadzi na strone HTML. Jedna HTML-owa obok innej,
    # ktora padla timeoutem albo 5xx, to moze byc chwilowa strona bledu CDN (przeglad 2.11).
    if not result and promo and not fails:
        raise HosterDead(f"kvs {page_url}: get_file prowadzi na reklame zamiast filmu")
    if not result:
        log.info("kvs: no resolvable get_file on %s", page_url)
        return None

    result.sort(key=lambda s: _quality_rank(s.quality), reverse=True)
    return result


def resolve_plain_get_file(
    page_url: str, *, base_url: str, label: str, timeout: float = 60.0
) -> list[StreamSource] | None:
    """KVS z jawnym get_file (porntrex, watchporn). Token get_file jest zwiazany z sesja
    (inna sesja dostaje 410), wiec 302 czytamy tutaj, w sesji ze strona, i oddajemy adres
    CDN (expires+md5, przenosny miedzy IP) bez pobierania z CDN. Gdy odczyt padnie, zostaje
    get_file; gdy padnie pobranie strony, probujemy fetch_tube_html bez rozwiazywania."""
    session, _status, html = open_page_session(page_url, timeout=timeout, label=label)
    if not html:
        html = fetch_tube_html(page_url, timeout=timeout)
        session = None  # inna sesja, jej token get_file nic nie da

    quality_by_var = {m.group(1).lower(): m.group(2).strip() for m in _TEXT_RE.finditer(html)}
    # Jak w resolve_kvs: niski timeout get_file i koniec prob, gdy dwie pierwsze jakosci
    # padly bez zadnego wyniku. Reszta jakosci zostaje wtedy jako sam get_file.
    gf_timeout = min(timeout, _GETFILE_TIMEOUT)
    fails = resolved = 0
    seen: set[str] = set()
    result: list[StreamSource] = []
    for m in _PLAIN_URL_RE.finditer(html):
        url = m.group(2)
        if url in seen:
            continue
        seen.add(url)
        final = None
        if session and not (fails >= 2 and not resolved):
            final = _get_file_location(session, base_url, url, gf_timeout, label)
            if final:
                resolved += 1
            else:
                fails += 1
        result.append(
            StreamSource(
                link=final or url,
                type="mp4",
                quality=quality_by_var.get(m.group(1).lower()) or None,
                referer=base_url + "/",
                raw={"mobile_direct_ok": True},
            )
        )
    if not result:
        # Martwe dopiero, gdy nie ma flashvars I komunikat stoi w miejscu playera (przeglad
        # kodu 2.11.2026); sam napis gdzies na stronie to za malo.
        block = _NO_PLAYER_RE.search(html or "")
        if block and _DEAD_RE.search(block.group(1)):
            raise HosterDead(f"{label} {page_url}: video deleted/removed")
        log.info("%s: no KVS video_url in flashvars on %s", label, page_url)
        return None
    result.sort(key=lambda s: _quality_rank(s.quality), reverse=True)
    return result
