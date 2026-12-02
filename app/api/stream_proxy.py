"""Stream proxy, pomost VPS↔phone dla podpisanych URL-i CDN-ów.

Wiele hosterów (luluvids/medixiru/cdnvids/bigcdn) bindą podpisany URL do IP klienta
który fetchował embed page. Gdy backend ekstraktuje URL z VPS-a, signature
weryfikuje VPS IP, telefon dostaje 403. Player na phonie kieruje requesty
*przez backend* (tym samym IP co podczas extracji) → CDN sprawdza signature
poprawnie i serwuje content.

Flow:
  1. /resolve packuje (url, referer) w token (HMAC-podpisany).
  2. Mobile dostaje `stream_url = /proxy/{token}/master.m3u8` (lub `.mp4`).
  3. ExoPlayer woła backend → backend strumieniuje content z origin URL.
  4. HLS: m3u8 manifest jest rewrited tak, że dziecięce segmenty/playlisty
     też idą przez proxy (chained tokens).

Token: base64url(json({u: url, r: referer, exp: unix_ts})) + HMAC-SHA256
podpisany shared secret z env (`STREAM_PROXY_SECRET`). TTL 4h żeby gracz mógł
oglądać dłuższe sceny + pause/seek bez ryzyka expired token.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import time
from typing import TYPE_CHECKING
from urllib.parse import quote, urljoin, urlparse, urlsplit

import asyncio
import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

if TYPE_CHECKING:
    from curl_cffi.requests import AsyncSession


router = APIRouter(prefix="/proxy", tags=["proxy"])
log = logging.getLogger(__name__)


DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
TOKEN_TTL_SEC = 4 * 60 * 60  # 4h


# Proxy pobiera tylko z publicznych adresow. Token mozna bylo podpisac publicznym kluczem
# z repo, a proxy szlo za przekierowaniami do 169.254.169.254, uslug dockera i hosta
# (przeglad kodu 2.11.2026). Sprawdzamy kazde zadanie httpx, takze kazdy skok
# przekierowania (hook "request"). Wynik DNS trzymamy chwile, bo proxy miniatur to
# najczesciej wolany endpoint.
_HOST_OK: dict[str, tuple[bool, float]] = {}
_HOST_OK_TTL_SEC = 300


def _ip_is_public(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    return a.is_global and not a.is_multicast


async def _host_is_public(host: str | None) -> bool:
    if not host:
        return False
    host = host.strip("[]").lower()
    try:
        ipaddress.ip_address(host)
        return _ip_is_public(host)
    except ValueError:
        pass
    # Nazwy bez kropki to uslugi dockera (db, worker, infisical) albo localhost.
    if "." not in host or host.endswith((".local", ".localhost", ".internal")):
        return False
    hit = _HOST_OK.get(host)
    now = time.time()
    if hit and hit[1] > now:
        return hit[0]
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
        ok = bool(infos) and all(_ip_is_public(i[4][0]) for i in infos)
    except OSError:
        return False  # bez zapamietania: chwilowy blad DNS
    if len(_HOST_OK) > 5000:
        _HOST_OK.clear()
    _HOST_OK[host] = (ok, now + _HOST_OK_TTL_SEC)
    return ok


async def _guard_request(request: httpx.Request) -> None:
    if not await _host_is_public(request.url.host):
        log.warning("proxy: blokuje adres niepubliczny %s", request.url.host)
        raise httpx.ConnectError(f"blocked non-public host {request.url.host}", request=request)


def _client(**kwargs) -> httpx.AsyncClient:
    """httpx.AsyncClient ze strazem adresow (kazdy skok przekierowania)."""
    return httpx.AsyncClient(event_hooks={"request": [_guard_request]}, **kwargs)


# URL-level redirect cache: target_url -> (final_resolved_url, expires_ts).
# Mobile ExoPlayer robi range-requesty per seek/preload, każdy hituje proxy z tym
# samym tokenem, proxy GET-uje target_url. Dla `porntrex.com/get_file/...` (a także
# fpoxxx, freshporno) URL jest **single-use**: pierwszy GET → 302 → CDN URL (time-bound),
# drugi GET → 410. Bez cache: drugi range = 410 → ExoPlayer fail → mobile fallback do
# `Linking.openURL(page_url)` → reklama (bug-reports `cee51c76`, `e2e365e3` 2026-05-22).
#
# Z cache: pierwszy GET follow-uje redirect, cache'uje final URL. Kolejne range hituje
# direct w CDN URL który jest time-bound (~1-2h), nie single-use. Mobile gra do końca
# bez fallbacku.
#
# TTL 1800s = 30 min: krócej niż typowy CDN signed-URL lifetime (~1h+), więc stale
# entries nie powodują 403 spam. Mobile po expiry retry-uje /resolve → fresh token.
_REDIRECT_CACHE: dict[str, tuple[str, float]] = {}
_REDIRECT_CACHE_TTL_SEC = 1800
_REDIRECT_CACHE_MAX = 1000


def _redirect_cache_get(target_url: str) -> str | None:
    entry = _REDIRECT_CACHE.get(target_url)
    if not entry:
        return None
    final, exp = entry
    if exp < time.time():
        _REDIRECT_CACHE.pop(target_url, None)
        return None
    return final


def _redirect_cache_put(target_url: str, final_url: str) -> None:
    if not final_url or target_url == final_url:
        return
    _REDIRECT_CACHE[target_url] = (final_url, time.time() + _REDIRECT_CACHE_TTL_SEC)
    if len(_REDIRECT_CACHE) > _REDIRECT_CACHE_MAX:
        cutoff = time.time()
        for k in list(_REDIRECT_CACHE.keys()):
            v = _REDIRECT_CACHE.get(k)
            if v is None or v[1] < cutoff:
                _REDIRECT_CACHE.pop(k, None)


def _redirect_cache_invalidate(target_url: str) -> None:
    _REDIRECT_CACHE.pop(target_url, None)


HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-encoding",
    "content-length",
}

# Nagłówki CORS hostera są bezużyteczne dalej i wręcz szkodliwe: mixdrop oddaje
# `Access-Control-Allow-Origin: https://mixdrop.my`, więc odbiornik Chromecasta (który
# ma zupełnie inny origin) odrzuciłby manifest. Wycinamy je i podstawiamy własne.
_UPSTREAM_CORS_HEADERS = {
    "access-control-allow-origin",
    "access-control-allow-methods",
    "access-control-allow-headers",
    "access-control-allow-credentials",
    "access-control-expose-headers",
}


def _with_cast_cors(headers: dict[str, str]) -> dict[str, str]:
    """Pozwól odtwarzać ten strumień z dowolnego origin.

    Po co: Chromecast pobiera plik SAM, ze swojego adresu, a przy HLS robi to przez
    Media Source Extensions, które wymagają zgody CORS. Bez tego telewizor dostaje
    manifest i go wyrzuca. Progresywne MP4 leci przez zwykły element `video` i o CORS
    nie pyta, ale ustawiamy jednakowo, żeby nie zależeć od tego, co akurat gra.

    Bezpieczne, bo dostęp do treści i tak reguluje podpisany token w ścieżce, a nie
    origin pytającego.
    """
    out = {k: v for k, v in headers.items() if k.lower() not in _UPSTREAM_CORS_HEADERS}
    out["Access-Control-Allow-Origin"] = "*"
    out["Access-Control-Allow-Methods"] = "GET, HEAD, OPTIONS"
    out["Access-Control-Allow-Headers"] = "Range"
    out["Access-Control-Expose-Headers"] = "Content-Length, Content-Range, Accept-Ranges"
    return out


def _secret() -> bytes:
    from app.config import get_settings

    settings = get_settings()
    s = settings.stream_proxy_secret or settings.api_keys_raw
    if not s:
        raise RuntimeError("STREAM_PROXY_SECRET (or API_KEYS) must be set")
    return s.encode("utf-8")


def make_token(
    url: str,
    referer: str | None = None,
    ttl_sec: int = TOKEN_TTL_SEC,
    *,
    refresh: str | None = None,
    refresh_hoster: str | None = None,
    impersonate: bool = False,
    stable_bucket_sec: int | None = None,
    producer: str | None = None,
) -> str:
    """Build proxy token.

    `refresh`: URL embed page do refetch gdy `url` zwraca 4xx. Proxy odbierze
    fresh stream URL z embed (np. mixdrop MDCore.wurl) gdy oryginalny token expired.
    `refresh_hoster`: hoster name dla refresh logic (mixdrop / etc.), proxy
    dispatch do dedicated re-extract logic.
    `impersonate`: użyć curl_cffi chrome120 zamiast httpx (dla hosterów z JA3 bot
    detection, mxcontent, cloudflare-protected).
    `stable_bucket_sec`: kwantyzuje czas bazowy expiry do okna N sekund, więc token
    (→ proxied URL) jest IDENTYCZNY dla wszystkich requestów w oknie. Bez tego `e`
    zawiera bieżący timestamp → URL inny przy każdym fetchu listy → expo-image cache
    miss → re-download miniatur za każdym razem. Dla thumbów (stabilne) dajemy 7d bucket
    → URL stały przez tydzień → disk-cache hit. exp = bucket_start + ttl (zawsze > now).
    """
    now = int(time.time())
    base = (now // stable_bucket_sec) * stable_bucket_sec if stable_bucket_sec else now
    payload: dict = {"u": url, "r": referer or "", "e": base + ttl_sec}
    if refresh:
        payload["rf"] = refresh
    if refresh_hoster:
        payload["rh"] = refresh_hoster
    if impersonate:
        payload["i"] = 1
    if producer:
        # Hoster oddający TREŚĆ manifestu (nie URL), `/proxy/hls` zawoła producenta
        # zamiast GET-a. Patrz app/extractors/hosters/loadvid.py.
        payload["mp"] = producer
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    sig = base64.urlsafe_b64encode(
        hmac.new(_secret(), raw, hashlib.sha256).digest()
    ).rstrip(b"=").decode("ascii")
    return f"{body}.{sig}"


def parse_token(token: str) -> dict:
    # Zly base64, znaki spoza ASCII w podpisie albo nie-JSON dawaly 500 zamiast 400
    # (przeglad kodu 2.11.2026).
    try:
        body_b64, sig_b64 = token.split(".", 1)
        raw = base64.urlsafe_b64decode(body_b64 + "==")
        sig = sig_b64.encode("ascii")
    except (ValueError, UnicodeEncodeError):
        raise HTTPException(status_code=400, detail="malformed token") from None
    expected = base64.urlsafe_b64encode(
        hmac.new(_secret(), raw, hashlib.sha256).digest()
    ).rstrip(b"=")
    if not hmac.compare_digest(expected, sig):
        raise HTTPException(status_code=403, detail="bad token sig")
    try:
        payload = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=400, detail="malformed token") from None
    if int(payload.get("e", 0)) < int(time.time()):
        raise HTTPException(status_code=410, detail="token expired")
    return payload


def _ascii_safe_url(url: str) -> str:
    """Encode non-ASCII chars w URL path/query, zachowując reserved chars dla URI.
    httpx wymaga ASCII headers, Referer z polskim/cyrillic/unicode (np. hqporner
    `Honies_№2.html`) wcześniej throw'ował UnicodeEncodeError (GOON-A). `quote`
    z `safe=":/?#[]@!$&'()*+,;=%"` zostawia URI structure nietkniętą, tylko
    enkoduje znaki spoza ASCII."""
    try:
        return quote(url, safe=":/?#[]@!$&'()*+,;=%~")
    except Exception:
        return url


def _build_headers(referer: str | None) -> dict[str, str]:
    h = {
        "User-Agent": DEFAULT_UA,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        # Bez tego httpx prosi o gzip, a `proxy_stream` przepuszcza cialo surowe (aiter_raw)
        # i zdejmuje Content-Encoding (HOP_BY_HOP): odtwarzacz dostawal skompresowane bajty
        # manifestu bez naglowka i konczyl na "Input does not start with the #EXTM3U header"
        # (xtremestream przez Cloudflare, 189 zdarzen w 7 dni do 2026-10-14). Strumienie
        # wideo i tak sie nie kompresuja, wiec identity nic nie kosztuje.
        "Accept-Encoding": "identity",
    }
    if referer:
        h["Referer"] = _ascii_safe_url(referer)
        try:
            host = urlparse(referer).hostname
            if host:
                h["Origin"] = _ascii_safe_url("https://" + host)
        except Exception:
            pass
    return h


_M3U8_URI_RE = re.compile(r'(URI=")([^"]+)(")', re.IGNORECASE)


def _rewrite_m3u8(content: str, base_url: str, referer: str | None) -> str:
    """Rewrite m3u8 manifest tak, że wszystkie sub-resourcey idą przez proxy.

    HLS manifest ma:
      - linie URI (segmenty .ts / sub-playlisty .m3u8), relatywne lub absolute
      - tagi typu `#EXT-X-KEY:METHOD=AES-128,URI="key.bin"`, też potrzebują rewrite
    Każdy URL → token + /proxy/{token}/<basename>.<ext>.
    """
    out: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            out.append(raw_line)
            continue
        if line.startswith("#"):
            # Match URI="..." inside #EXT-X-KEY / #EXT-X-MEDIA / etc.
            def _sub(m: re.Match) -> str:
                inner = urljoin(base_url, m.group(2))
                t = make_token(inner, referer)
                return f'{m.group(1)}/proxy/{t}/seg{m.group(3)}'
            new_line = _M3U8_URI_RE.sub(_sub, raw_line)
            out.append(new_line)
            continue
        # Resource URI line
        absolute = urljoin(base_url, line)
        t = make_token(absolute, referer)
        # Zachowaj rozszerzenie żeby ExoPlayer rozpoznał content-type:
        ext = os.path.splitext(urlparse(absolute).path)[1].lstrip(".") or "ts"
        out.append(f"/proxy/{t}/seg.{ext}")
    return "\n".join(out) + "\n"


def _absolutize_m3u8(content: str, base_url: str) -> str:
    """Rewrite m3u8 tak, że child-URL-e (variant/segmenty/key) są ABSOLUTNE na CDN,
    NIE przez proxy. Dla direct-HLS passthrough (`/proxy/hls/...`): telefon ciągnie je
    bezpośrednio z CDN-a (phone IP, time-bound token). Relatywne → absolute (urljoin),
    absolute → bez zmian. Odwrotność `_rewrite_m3u8` (który wszystko proxifikuje)."""
    out: list[str] = []
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            out.append(raw_line)
            continue
        if line.startswith("#"):
            def _sub(m: re.Match) -> str:
                return f"{m.group(1)}{urljoin(base_url, m.group(2))}{m.group(3)}"
            out.append(_M3U8_URI_RE.sub(_sub, raw_line))
            continue
        out.append(urljoin(base_url, line))
    return "\n".join(out) + "\n"


@functools.lru_cache(maxsize=1)
def _fallback_proxy_url() -> str | None:
    """Residential proxy, uzywany TYLKO gdy CDN odrzucil nasz adres IP.

    NIE wstawiaj niczego miedzy dekorator trasy a `proxy_image`: przy pierwszym podejsciu
    ta funkcja wladowala sie wlasnie tam i `@router.get` udekorowal JA, wiec /proxy/img/
    oddawalo URL proxy razem z loginem i haslem jako JSON.
    """
    from app.config import get_settings

    return get_settings().brightdata_proxy_url or None


@router.get("/img/{token}/{_basename:path}")
async def proxy_image(
    token: str,
    _basename: str,
    request: Request,
) -> Response:
    """Image proxy, używany dla thumbnaili z CDN-ów wymagających Referera
    (hqporner i inne porn-app sourcy). Mobile expo-image nie wysyła Referera
    domyślnie, CDN zwraca 403. Backend dodaje Referer i streamuje obrazek.

    Cache-Control: public,max-age=86400, thumby są stabilne, klient może cachować."""
    payload = parse_token(token)
    target = payload["u"]
    referer = payload["r"] or None
    headers = _build_headers(referer)
    if payload.get("i"):
        # Obrazki za Cloudflare, ktory odrzuca klientow bez odcisku przegladarki: novelcrow
        # (komiksy, 26.11.2026) daje 403 "Attention Required" i httpx, i OkHttp telefonu,
        # a curl_cffi z odciskiem Chrome dostaje 200.
        return await _impersonated_image(target, referer)
    timeout = httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=5.0)
    async with _client(timeout=timeout, follow_redirects=True) as client:
        try:
            r = await client.get(target, headers=headers)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as e:
            # CDN connect/timeout, transient (np. Cloudflare 523 origin unreachable
            # gdy upstream host jest off). Log INFO + 503, mobile renderuje placeholder.
            # Bez tego Sentry dostawał setki ERROR-ów (GOON-D/6) z każdym broken
            # tube'em, spam-szumiło real-issues.
            log.info("img proxy connect/timeout for %s: %s", target, e)
            return Response(content=b"", status_code=503, media_type="image/jpeg")
        except Exception as e:
            log.warning("img proxy fetch failed for %s: %s", target, e)
            raise HTTPException(status_code=502, detail=f"img fetch failed: {e}") from e
        if r.status_code in (401, 403):
            # Referer moze byc z INNEGO serwisu niz host obrazka. Zdarza sie, gdy tube
            # zaciaga miniaturki cudzego CDN-a: fullporner zapisuje pliki z
            # fastporndelivery.hqporner.com, a my dokladalismy Referer fullporner.com,
            # ktorego CDN nie akceptuje. Pomiar 2026-08-20 na tym samym pliku:
            # Referer fullporner.com 403 (153 B), brak Referera 403, Referer hqporner.com
            # 200 (30 kB), Referer rowny wlasnemu hostowi obrazka 200. Skutkiem byly
            # puste kafelki podpisane FULLPORNER na liscie hqporner (zgloszenie 1df50de3).
            # Ponawiamy raz z wlasnym originem obrazka, bo to dziala dla calej tej klasy
            # przypadkow i nie zmienia zachowania tam, gdzie pierwsza proba sie udaje.
            parts = urlsplit(str(r.url) or target)
            own = f"{parts.scheme}://{parts.netloc}/"
            if own != (referer or ""):
                try:
                    r2 = await client.get(target, headers=_build_headers(own))
                    if r2.status_code < 400:
                        r = r2
                except Exception as e:
                    log.info("img proxy retry z wlasnym originem padl %s: %s", target, e)
        if r.status_code in (401, 403, 429):
            # Ostatnia deska ratunku: CDN blokuje NASZ adres IP, nie zapytanie. Miniaturki
            # fullvideosporn (tn.sextu.com) oddaja z serwerowni 429 przy kazdej probie
            # (3/3, tez po przerwie), a przez residential proxy 200 i 26 kB. Stad puste
            # kafelki mimo poprawnych adresow w bazie (zgloszenie f4995691). Obrazek ma
            # kilkadziesiat kB i klient cachuje go na dobe, wiec to nie jest ten sam
            # przypadek co proxowanie wideo. Sciagamy tylko wtedy, gdy host nas odrzucil.
            proxy_url = _fallback_proxy_url()
            if proxy_url:
                try:
                    async with _client(
                        timeout=timeout, follow_redirects=True, proxy=proxy_url
                    ) as pclient:
                        r3 = await pclient.get(target, headers=headers)
                    if r3.status_code < 400:
                        r = r3
                    else:
                        log.info("img proxy: proxy tez oddal %d dla %s", r3.status_code, target)
                except Exception as e:
                    log.info("img proxy: proba przez proxy padla %s: %s", target, e)
        if r.status_code >= 400:
            # Upstream 4xx/5xx dla thumba, degraded zamiast raise (placeholder w mobile).
            # GOON-5 (Cloudflare 523) i GOON-D, bezsensowny noise w Sentry, lepiej
            # info log + 502 pass-through bez exception.
            log.info("img proxy upstream %d for %s", r.status_code, target)
            # Lista wezmie nastepnym razem miniature z innego zrodla sceny (app/dead_thumbs.py).
            from app import dead_thumbs

            dead_thumbs.remember(target, r.status_code)
            if r.status_code == 404 and ".eporner.com/" in target:
                # 404 na miniaturze eporner prawie zawsze znaczy usuniety film; strona
                # jest sprawdzana w tle przed oznaczeniem (app/dead_sources.py).
                from app import dead_sources

                dead_sources.eporner_thumb_404(target)
            return Response(
                content=b"",
                status_code=502 if r.status_code >= 500 else r.status_code,
                media_type="image/jpeg",
            )
        ct = r.headers.get("content-type", "image/jpeg")
        # Atrapy zamiast obrazka (zgloszenia eb20f1c0/4d8d5daf, latestpornvideo): pixhost
        # przekierowuje usuniete obrazki na baner `/image/removed.png`, a link do strony
        # podgladu (`pixhost.to/show/...`) daje HTML. Oba szly do apki jako 200, wiec kafelek
        # pokazywal baner albo byl pusty. 404 = apka rysuje swoj zastepnik.
        final_url = str(getattr(r, "url", "") or "")
        # Tylko text/*: czesc CDN-ow (S3) podaje prawdziwe obrazki jako octet-stream.
        if final_url.endswith("/image/removed.png") or ct.lower().startswith("text/"):
            log.info("img proxy: atrapa zamiast obrazka (%s, %s) dla %s", ct, final_url[:80], target)
            from app import dead_thumbs

            dead_thumbs.remember(target, 404)
            return Response(content=b"", status_code=404, media_type="image/jpeg")
        return Response(
            content=r.content,
            media_type=ct,
            headers={"Cache-Control": "public, max-age=86400"},
        )


async def _impersonated_image(target: str, referer: str | None) -> Response:
    from curl_cffi.requests import AsyncSession

    session = AsyncSession()
    kw = {"impersonate": "chrome", "timeout": 30, "headers": {"Referer": referer} if referer else None}
    try:
        r = await _cffi_get(session, target, **kw)
        proxy_url = _fallback_proxy_url()
        if r is not None and r.status_code in (403, 429) and proxy_url:
            # novelcrow liczy zapytania z adresu serwera i przy szybkim przewijaniu czytnika
            # oddaje 429 (18 stron w 5 min, 26.11.2026). Jak przy miniaturach: drugi raz przez
            # proxy ISP. verify=False, bo proxy podmienia certyfikat (jak page_get).
            r2 = await _cffi_get(session, target, proxy=proxy_url, verify=False, **kw)
            if r2 is not None and r2.status_code < 400:
                r = r2
    except Exception as e:
        log.info("img proxy (chrome) %s: %s", target, e)
        return Response(content=b"", status_code=503, media_type="image/jpeg")
    finally:
        await session.close()
    if r is None or r.status_code >= 400:
        log.info("img proxy (chrome) upstream %s for %s", getattr(r, "status_code", "blocked"), target)
        return Response(content=b"", status_code=502, media_type="image/jpeg")
    ct = r.headers.get("content-type", "image/jpeg")
    if ct.lower().startswith("text/"):
        return Response(content=b"", status_code=404, media_type="image/jpeg")
    return Response(content=r.content, media_type=ct, headers={"Cache-Control": "public, max-age=604800"})


# sxyprn on-demand thumbnail resolve (bug 2026-06-10). trafficdeposit poster token
# żyje ~1h (bucket godzinowy), więc URL-i NIE da się przechować, resolvujemy bieżący
# og:image ze strony /post/<id> przy serwowaniu. Cache resolved poster URL ~40min
# (< 1h TTL). Klient dostaje STABILNY /proxy/sxyprn-thumb/<id> → cache'uje bajty na
# stałe (treść postera niezmienna), więc fetchujemy stronę post ~raz per post.
_SXYPRN_POSTER_CACHE: dict[str, tuple[str, float]] = {}
_SXYPRN_POSTER_TTL = 2400
_OG_IMG_RE = re.compile(r"og:image[\"'][^>]*content=[\"']([^\"']+)", re.IGNORECASE)
_OG_IMG_RE2 = re.compile(r"content=[\"']([^\"']+)[\"'][^>]*property=[\"']og:image", re.IGNORECASE)
_VID_POSTER_RE = re.compile(r"<video[^>]*poster=[\"']([^\"']+)", re.IGNORECASE)
_SXYPRN_PID_RE = re.compile(r"^[0-9a-f]{6,40}$")


# youporn on-demand thumbnail (bug-report bebf8c92 2026-07-25 "miniaturki z youporn
# nie działają"). youporn przeszedł dla części katalogu na imgproxy z PODPISANYM URL-em
# (`.../original_<id>.mov/plain/rs:fit:1280:720/vts:N?hash=...&validto=<ts>`), taki URL
# wygasa, więc zapisany w bazie po czasie zwraca 410 (audit 2026-07-26: 8666 z 62930
# źródeł youporn). Reszta katalogu ma stare statyczne `.../original/N.jpg`, które działają
# bezterminowo, tych NIE ruszamy (żaden dodatkowy fetch). Tu, jak w sxyprn, resolvujemy
# świeży URL przy serwowaniu; klient dostaje stabilny `/proxy/youporn-thumb/<video_id>`.
_YOUPORN_POSTER_CACHE: dict[str, tuple[str, float]] = {}
_YOUPORN_POSTER_TTL = 1800
_YOUPORN_VID_RE = re.compile(r"^\d{4,12}$")
_YP_JSONLD_THUMB_RE = re.compile(r'"thumbnailUrl"\s*:\s*"([^"]+)"', re.IGNORECASE)


def _remember_poster(
    cache: dict[str, tuple[str, float]], key: str, poster: str, expires: float, now: float
) -> None:
    cache[key] = (poster, expires)
    if len(cache) > 8000:
        for k in [k for k, v in list(cache.items()) if v[1] < now]:
            cache.pop(k, None)


async def _poster_response(
    client: httpx.AsyncClient,
    poster: str,
    referer: str,
    cache: dict[str, tuple[str, float]],
    key: str,
    fail_msg: str,
) -> Response:
    """Bajty postera z Refererem. Blad (np. wygasly podpis) zdejmuje adres z `cache`,
    wiec nastepne zapytanie rozwiaze go od nowa."""
    try:
        pr = await client.get(poster, headers=_build_headers(referer))
    except Exception as e:
        log.info(fail_msg, key, e)
        return Response(content=b"", status_code=502, media_type="image/jpeg")
    if pr.status_code >= 400:
        cache.pop(key, None)
        return Response(content=b"", status_code=502, media_type="image/jpeg")
    return Response(
        content=pr.content,
        media_type=pr.headers.get("content-type", "image/jpeg"),
        headers={"Cache-Control": "public, max-age=604800"},
    )


@router.get("/youporn-thumb/{video_id}")
async def youporn_thumb(video_id: str) -> Response:
    """On-demand poster youporn (podpisany URL imgproxy wygasa, więc nie da się go
    trzymać w bazie). Stabilny URL per video_id → klient cache'uje bajty."""
    import html as _htmllib

    vid = video_id.split(".")[0]
    if not _YOUPORN_VID_RE.match(vid):
        raise HTTPException(status_code=400, detail="bad video_id")
    now = time.time()
    cached = _YOUPORN_POSTER_CACHE.get(vid)
    poster = cached[0] if (cached and cached[1] > now) else None
    timeout = httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=5.0)
    page = f"https://www.youporn.com/watch/{vid}/"
    async with _client(timeout=timeout, follow_redirects=True) as client:
        if poster is None:
            try:
                r = await client.get(page, headers=_build_headers(None))
            except Exception as e:
                log.info("youporn-thumb page fetch failed %s: %s", vid, e)
                return Response(content=b"", status_code=502, media_type="image/jpeg")
            html_txt = r.text
            m = (
                _YP_JSONLD_THUMB_RE.search(html_txt)
                or _OG_IMG_RE.search(html_txt)
                or _OG_IMG_RE2.search(html_txt)
                or _VID_POSTER_RE.search(html_txt)
            )
            if not m:
                return Response(content=b"", status_code=404, media_type="image/jpeg")
            # JSON-LD escapuje `\/`, a og:image ma encje HTML (`&amp;`), bez unescape
            # podpis w query jest zepsuty i CDN oddaje 403.
            poster = _htmllib.unescape(m.group(1).strip().replace("\\/", "/"))
            if poster.startswith("//"):
                poster = "https:" + poster
            _remember_poster(_YOUPORN_POSTER_CACHE, vid, poster, now + _YOUPORN_POSTER_TTL, now)
        return await _poster_response(
            client, poster, page, _YOUPORN_POSTER_CACHE, vid,
            "youporn-thumb poster fetch failed %s: %s",
        )


@router.get("/sxyprn-thumb/{post_id}")
async def sxyprn_thumb(post_id: str) -> Response:
    """On-demand poster sxyprn. URL stabilny per post_id (klient cache'uje bajty);
    backend resolvuje bieżący og:image (token ~1h) i streamuje z Refererem."""
    pid = post_id.split(".")[0]  # zdejmij ewentualne .jpg
    if not _SXYPRN_PID_RE.match(pid):
        raise HTTPException(status_code=400, detail="bad post_id")
    now = time.time()
    cached = _SXYPRN_POSTER_CACHE.get(pid)
    poster = cached[0] if (cached and cached[1] > now) else None
    timeout = httpx.Timeout(connect=10.0, read=20.0, write=10.0, pool=5.0)
    async with _client(timeout=timeout, follow_redirects=True) as client:
        if poster is None:
            try:
                r = await client.get(
                    f"https://sxyprn.com/post/{pid}.html", headers=_build_headers(None)
                )
            except Exception as e:
                log.info("sxyprn-thumb page fetch failed %s: %s", pid, e)
                return Response(content=b"", status_code=502, media_type="image/jpeg")
            html = r.text
            if "Post Not Found" in html:
                # Post usuniety, czyli strumien tez (ta sama strona). Oznaczamy zrodlo w tle,
                # zeby scena zniknela z list, zamiast czekac na klikniecie (2026-09-19).
                from app import dead_sources

                dead_sources.sxyprn_post_not_found(pid)
                return Response(content=b"", status_code=404, media_type="image/jpeg")
            m = _OG_IMG_RE.search(html) or _OG_IMG_RE2.search(html) or _VID_POSTER_RE.search(html)
            if not m:
                return Response(content=b"", status_code=404, media_type="image/jpeg")
            poster = m.group(1).strip()
            if poster.startswith("//"):
                poster = "https:" + poster
            _remember_poster(_SXYPRN_POSTER_CACHE, pid, poster, now + _SXYPRN_POSTER_TTL, now)
        return await _poster_response(
            client, poster, "https://sxyprn.com/", _SXYPRN_POSTER_CACHE, pid,
            "sxyprn-thumb poster fetch failed %s: %s",
        )


#: Po tych statusach proxy pobiera strone tube na nowo (gdy token ma rf + rh "tube:...").
#: 503 dopiero po nieudanym ponowieniu: nowy token bywa kierowany na inny wezel CDN.
_TUBE_REFRESH_STATUSES = frozenset({403, 404, 410, 503})
_QUALITY_IN_URL_RE = re.compile(r"_(\d{3,4})[a-z]?\.mp4", re.IGNORECASE)


async def _fresh_tube_link(sitetag: str, page_url: str, old_target: str) -> str | None:
    """Swiezy adres pliku z ekstraktora tube, w tej samej jakosci co `old_target`.

    hdporn.gg / fullmovies.xxx: get_file jest przypiety do IP ladujacego strone i bywa
    jednorazowy. Telefon, ktoremu nie wyszedl wlasny resolver, dostawal od proxy ten sam
    zuzyty adres i konczyl na 410/503 (14 urzadzen w tydzien z samymi porazkami, 2026-10-02).
    """
    import anyio

    from app.extractors import try_extract

    try:
        sources = await anyio.to_thread.run_sync(lambda: try_extract(sitetag, page_url))
    except Exception as e:  # noqa: BLE001 (HosterDead/TubePageError: zostaje stary blad)
        log.info("proxy: odswiezenie %s nie wyszlo: %s", page_url, e)
        return None
    links = [s.link for s in (sources or []) if s.link]
    if not links:
        return None
    want = _QUALITY_IN_URL_RE.search(old_target)
    if want:
        for link in links:
            m = _QUALITY_IN_URL_RE.search(link)
            if m and m.group(1) == want.group(1):
                return link
    return links[0]


_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})


async def _cffi_get(session: AsyncSession, url: str, *, max_hops: int = 5, **kwargs):
    """GET przez curl_cffi z przekierowaniami pod straza adresow, jak `_client` dla httpx:
    curl sam szedl za Location, wiec podpisany adres publiczny mogl przekierowac proxy do
    sieci dockera (przeglad kodu 12.11.2026). None, gdy ktorys skok wskazuje adres
    niepubliczny albo przekierowan jest za duzo."""
    for _ in range(max_hops + 1):
        if not await _host_is_public(urlparse(url).hostname):
            log.warning("proxy: blokuje adres niepubliczny %s", urlparse(url).hostname)
            return None
        r = await session.get(url, allow_redirects=False, **kwargs)
        location = r.headers.get("location")
        if r.status_code not in _REDIRECT_CODES or not location:
            return r
        if kwargs.get("stream"):
            await r.aclose()
        url = urljoin(url, location)
    return None


async def _refetch_mixdrop_url(session: AsyncSession, embed_url: str) -> str | None:
    """Re-fetch mixdrop embed, decode P.A.C.K.E.R., extract fresh MDCore.wurl.
    Cookies persist w session, użytkowane potem do mp4 GET (same-session bind).
    UA + Accept wymagane, bez tego mixdrop zwraca minimalny body (bez packera).
    """
    from yt_dlp.utils import decode_packed_codes
    embed_headers = {
        "User-Agent": DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        r = await _cffi_get(session, embed_url, headers=embed_headers, impersonate="chrome120",
                            timeout=15)
        if r is None or r.status_code != 200:
            return None
        m = re.search(r"eval\(function\(p,a,c,k,e,d\)\{.+?\}\(.+?\)\)", r.text, re.DOTALL)
        if not m:
            return None
        decoded = decode_packed_codes(m.group(0))
        url_m = re.search(r'MDCore\.wurl\s*=\s*"([^"]+\.mp4[^"]*)"', decoded)
        if not url_m:
            return None
        url = url_m.group(1)
        if url.startswith("//"):
            url = "https:" + url
        return url
    except Exception as e:
        log.warning("refetch mixdrop failed for %s: %s", embed_url, e)
        return None


async def _curl_cffi_stream(
    target: str,
    headers: dict,
    *,
    refetch_url: str | None = None,
    refetch_hoster: str | None = None,
) -> Response:
    """Fallback dla hosterów które detect plain httpx JA3 jako bot (mxcontent,
    cloudflare-protected CDNs). curl_cffi async z chrome120 impersonate ma
    identyczny TLS fingerprint jak prawdziwy Chrome → CDN go przepuszcza.

    Gdy `refetch_url` ustawione i mp4 GET zwraca 4xx, re-fetcha embed page
    w SAME session żeby odświeżyć cookies + dostać nowy mp4 URL (same-session
    bind dla mxcontent). Bez tego mixdrop mp4 token expires + brak cookies → 403.
    """
    from curl_cffi.requests import AsyncSession

    session = AsyncSession()
    try:
        # Dla mixdrop: ZAWSZE refetch embed jako PIERWSZE (przed mp4) żeby session
        # miała fresh cookies. Initial mp4 attempt z expired/old token + brak
        # cookies = 403 + anti-bot flag w cookies → blokuje retry też.
        if refetch_url and refetch_hoster == "mixdrop":
            new_mp4 = await _refetch_mixdrop_url(session, refetch_url)
            if new_mp4:
                target = new_mp4
                log.info("mixdrop fresh-extract mp4 %s", new_mp4[:80])

        upstream = await _cffi_get(
            session,
            target,
            headers=headers,
            impersonate="chrome120",
            stream=True,
            timeout=120,
        )
        if upstream is None:
            await session.close()
            return _upstream_error_response(403, {}, target)
        log.info("mixdrop mp4 fetch %s → %d", target[:60], upstream.status_code)
        if upstream.status_code >= 400:
            await session.close()
            return _upstream_error_response(upstream.status_code, dict(upstream.headers), target)

        out_headers = _with_cast_cors(
            {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_BY_HOP}
        )

        async def streamer():
            try:
                async for chunk in upstream.aiter_content():
                    yield chunk
            finally:
                await session.close()

        return StreamingResponse(
            streamer(),
            status_code=upstream.status_code,
            headers=out_headers,
            media_type=upstream.headers.get("content-type", "application/octet-stream"),
        )
    except Exception as e:
        try:
            await session.close()
        except Exception:
            pass
        log.warning("curl_cffi proxy failed for %s: %s", target, e)
        raise HTTPException(status_code=502, detail=f"proxy error: {e}") from e


async def _produce_manifest(producer: str, embed_url: str) -> str | None:
    """Zawołaj hoster-producenta manifestu w threadpoolu (curl_cffi jest sync)."""
    import anyio

    if producer == "loadvid":
        from app.extractors.hosters import loadvid

        try:
            return await anyio.to_thread.run_sync(
                functools.partial(loadvid.fetch_manifest, embed_url, timeout=25.0)
            )
        except Exception as e:
            log.info("proxy-hls producer loadvid failed %s: %s", embed_url, e)
            return None
    log.warning("proxy-hls: unknown manifest producer %r", producer)
    return None


_CHALLENGE_COOKIE_RE = re.compile(r"document\.cookie\s*=\s*'([^=]+)=([^;']+)")


def _challenge_cookie(r: httpx.Response) -> str | None:
    """Ciasteczko z odpowiedzi-wyzwania sieci TXXX (vjav i rodzina), albo None.

    Serwis dlawi ruch z serwerowni: zamiast tresci oddaje 429 i mikroskopijna strone,
    ktora w JS ustawia jedno ciasteczko i przeladowuje sie. Wartosc stoi WPROST w tej
    odpowiedzi, wiec wystarczy ja odczytac i powtorzyc zapytanie, bez wykonywania JS.

    Ekstraktor vjav robil to od 2026-08-21 przy `videofile.php`, ale adres manifestu
    oddawany odtwarzaczowi tej sztuczki nie dostawal. Skutek: `try_extract` konczyl sie
    sukcesem, wiec zrodlo wygladalo na zywe, a `/proxy/hls` przy kazdym odtworzeniu
    dostawal 429 i oddawal blad. Stad 587 bledow i ZERO udanych odtworzen na vjav w
    ciagu 14 dni, przy 58 779 zrodel.
    """
    if r.status_code != 429 or len(r.content) > 4096:
        return None
    m = _CHALLENGE_COOKIE_RE.search(r.text)
    return f"{m.group(1)}={m.group(2)}" if m else None


@router.get("/hls/{token}/{_basename:path}")
async def proxy_hls_manifest(token: str, _basename: str) -> Response:
    """Direct-HLS manifest passthrough dla time-bound (mobile_direct_ok) m3u8 hosterów.

    Problem: expo-video 2.0.6 nie ma `contentType`, więc ExoPlayer zgaduje typ z URL.
    Time-bound manifesty których ścieżka NIE kończy się `.m3u8` (pornhat:
    `.../552351,_360p.mp4,.mp4,_720p.mp4,?...`) → ExoPlayer leci Mp4Extractor →
    UnrecognizedInputFormat → fallback na pełny `/proxy/` → CAŁE wideo przez VPS
    (privatehost 466 hitów/48h, audit 2026-06-11).

    Tu serwujemy SAM manifest pod `play.m3u8` (ExoPlayer → HlsMediaSource), a child-URL-e
    (variant/segmenty) zostają ABSOLUTNE na CDN → telefon ciągnie je DIRECT (phone IP,
    token time-bound działa cross-IP; Referer propaguje Media3 na child-requesty,
    zweryfikowane cross-IP 2026-06-11). Przez VPS leci tylko ~1KB manifestu, nie segmenty.
    Tylko dla mobile_direct_ok (gdzie segmenty z definicji działają cross-IP); IP-bound
    hostery dalej idą pełnym `/proxy/`."""
    payload = parse_token(token)
    target = payload["u"]
    referer = payload.get("r") or None

    # Hoster-producent: manifest nie ma własnego URL-a (loadvid oddaje jego TREŚĆ
    # dopiero na POST /videos/resolve-token), więc zamiast GET-a wołamy producenta.
    producer = payload.get("mp")
    if producer == "xtremestream":
        # Manifest ma segmenty AES-128 i klucz pod WZGLEDNYM `key.bin` (ten sam token, ta
        # sama trasa), wiec nie absolutyzujemy: segmenty juz sa pelnymi adresami CDN, a klucz
        # telefon pobiera spod `/proxy/hls/<token>/key.bin`. Szczegoly: hosters/xtremestream.py.
        import anyio
        from app.extractors.hosters import xtremestream

        if _basename.endswith("key.bin"):
            key = await anyio.to_thread.run_sync(functools.partial(xtremestream.fetch_key, target))
            if not key:
                raise HTTPException(status_code=502, detail="key fetch failed")
            return Response(
                content=key,
                media_type="application/octet-stream",
                headers=_with_cast_cors({"Cache-Control": "no-store"}),
            )
        manifest = await anyio.to_thread.run_sync(
            functools.partial(xtremestream.build_manifest, target, key_uri="key.bin")
        )
        if manifest is None:
            raise HTTPException(status_code=502, detail="manifest producer failed")
        return Response(
            content=manifest,
            media_type="application/vnd.apple.mpegurl",
            headers=_with_cast_cors({"Cache-Control": "no-store"}),
        )
    if producer:
        manifest = await _produce_manifest(producer, target)
        if manifest is None:
            raise HTTPException(status_code=502, detail="manifest producer failed")
        return Response(
            content=_absolutize_m3u8(manifest, base_url=target),
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-store"},
        )

    headers = _build_headers(referer)
    async with _client(follow_redirects=True, timeout=20.0) as client:
        try:
            r = await client.get(target, headers=headers)
            if (ck := _challenge_cookie(r)) is not None:
                r = await client.get(target, headers=dict(headers, Cookie=ck))
        except httpx.HTTPError as e:
            log.info("proxy-hls fetch failed %s: %s", target, e)
            raise HTTPException(status_code=502, detail="manifest fetch failed") from e
    if r.status_code >= 400:
        return _upstream_error_response(r.status_code, dict(r.headers), target)

    # Hoster potrafi oddac 200 z trescia, ktora manifestem NIE jest (strona bledu albo
    # reklama zamiast playlisty). Bez tej kontroli przepuszczalismy takie cos dalej jako
    # `application/vnd.apple.mpegurl` ze statusem 200, a odtwarzacz konczyl komunikatem
    # "Input does not start with the #EXTM3U header" (perverzija, 203 zdarzenia/14 dni).
    # Gorsze od samego bledu bylo to, ze przy statusie 200 apka uznawala odpowiedz za
    # dobra i nie probowala odswiezyc zrodla. Oddajemy 502, zeby wlaczyla sie normalna
    # sciezka ponowienia.
    if not r.text.lstrip("﻿ \t\r\n").startswith("#EXTM3U"):
        log.info(
            "proxy-hls: odpowiedz 200 nie jest manifestem (%dB) dla %s", len(r.content), target
        )
        raise HTTPException(status_code=502, detail="upstream returned non-manifest body")

    rewritten = _absolutize_m3u8(r.text, base_url=str(r.url))
    return Response(
        content=rewritten,
        media_type="application/vnd.apple.mpegurl",
        headers=_with_cast_cors({"Cache-Control": "no-store"}),
    )


@router.get("/{token}/{_basename:path}")
async def proxy_stream(
    token: str,
    _basename: str,
    request: Request,
) -> Response:
    payload = parse_token(token)
    original_target = payload["u"]
    referer = payload["r"] or None
    use_impersonate = bool(payload.get("i"))
    refetch_url = payload.get("rf")
    refetch_hoster = payload.get("rh")

    # Jeśli ten target był już wcześniej follow-redirect-ed, użyj cached final URL.
    # Powód: porntrex `get_file/` 410 po reuse, patrz `_REDIRECT_CACHE` docstring.
    cached_target = _redirect_cache_get(original_target)
    target = cached_target or original_target

    # Forwardujemy Range header (HLS/MP4 player robi byte-range fetches dla seek/preload)
    headers = _build_headers(referer)
    range_h = request.headers.get("range")
    if range_h:
        headers["Range"] = range_h

    # Hostery które wymagają Chrome JA3 fingerprint (mxcontent / cloudflare-protected
    # CDNs), od razu używamy curl_cffi zamiast httpx żeby uniknąć 403→retry round-trip.
    # Token `i=1` flag ustawiana przez extractor dla tych hostów (mixdrop.py).
    if use_impersonate:
        return await _curl_cffi_stream(
            target, headers,
            refetch_url=refetch_url, refetch_hoster=refetch_hoster,
        )

    # Krótszy timeout na request, ale długi read żeby streaming nie zerwał
    timeout = httpx.Timeout(connect=15.0, read=120.0, write=30.0, pool=10.0)
    # Path-hint dla wstępnej decyzji, ale FINAL decyzja po content-type response.
    # Powód: pornhat `get_file/.../<id>.mp4/` 302 → CDN m3u8 manifest mimo `.mp4`
    # w path. Bez content-type check proxy traktuje jako binary, mobile dostaje
    # m3u8 z RAW CDN URLs (IP-bound do VPS) → "no extractors" w ExoPlayer.
    # `_basename` to `play.m3u8` nadane w `_proxify_link` z typu zrodla, wiec manifest bez
    # `.m3u8` w sciezce upstreamu (xtremestream `xs1.php?data=`) tez trafia do przepisania,
    # zamiast leciec dalej jako plik z absolutnymi adresami segmentow.
    path_suggests_m3u8 = (
        urlparse(target).path.lower().endswith(".m3u8") or _basename.lower().endswith(".m3u8")
    )

    client = _client(timeout=timeout, follow_redirects=True)

    async def _send() -> httpx.Response:
        # Zawsze GET (ExoPlayer; HEAD niepotrzebny, proxy zwraca pelne odpowiedzi), zawsze
        # biezacy `target` i `headers`, bo ponowienia nizej je zmieniaja.
        return await client.send(
            client.build_request("GET", target, headers=headers),
            stream=True,
            follow_redirects=True,
        )

    try:
        # Sprobój streaming send PIERWSZY, sprawdź content-type po headers,
        # potem decyzja: rewrite manifest vs stream binary.
        upstream = await _send()
        # Przejściowy błąd SERWERA upstreamu → jedno ponowienie, zanim oddamy błąd
        # do playera. Te CDN-y stoją na wielu węzłach (galaxyporn: 203.188.166.163,
        # 185.237.106.182, 185.237.107.133), więc druga próba zwykle trafia w zdrowy.
        #
        # Telemetria 30 dni: 502/503 to JEDYNA klasa błędów playbacku przy kilku
        # niezależnych źródłach naraz (porndoe 65, 8kporner 37, galaxyporn 22), przy
        # 1310 udanych odtworzeniach samego galaxyporn, czyli 1,9%. Zgłoszenie
        # 7f2234eb („samo wideo działa a aplikacja zgłasza problem z hostem") to
        # dokładnie ten przypadek: dla usera wygląda na zepsute źródło, a to mignięcie.
        #
        # Ponawiamy TYLKO 502/503/504 (GET jest idempotentny, segment HLS to zwykły
        # GET). 4xx zostawiamy: 403/410 to wygasły token, a nie chwilowa awaria, i mają
        # własną ścieżkę z invalidacją cache niżej.
        if upstream.status_code in (502, 503, 504):
            await upstream.aclose()
            await asyncio.sleep(0.25)
            log.info("proxy: upstream %d, ponawiam %s", upstream.status_code, target[:70])
            upstream = await _send()
        # okcdn (OK.ru, porndupe) odrzuca obcy naglowek Origin kodem 400, a _build_headers
        # dokleja go zawsze, gdy znamy Referer. Przegladarka przy zwyklym <video> Origin
        # nie wysyla. Bez tego kazdy zapasowy proxy porndupe konczyl sie 502 (2026-10-02:
        # ten sam adres z Refererem 206, z Refererem i Originem 400).
        if upstream.status_code == 400 and "Origin" in headers:
            await upstream.aclose()
            headers.pop("Origin", None)
            log.info("proxy: upstream 400 z Origin, ponawiam bez niego %s", target[:70])
            upstream = await _send()
        if (
            upstream.status_code in _TUBE_REFRESH_STATUSES
            and refetch_url
            and (refetch_hoster or "").startswith("tube:")
        ):
            fresh = await _fresh_tube_link(refetch_hoster[5:], refetch_url, target)
            if fresh:
                log.info("proxy: upstream %d, swiezy adres z %s", upstream.status_code, refetch_url[:70])
                await upstream.aclose()
                target = fresh
                cached_target = None  # nowy cel: po sukcesie cache dostanie jego koncowy adres
                upstream = await _send()
        if upstream.status_code >= 400:
            status = upstream.status_code
            ups_headers = dict(upstream.headers)
            await upstream.aclose()
            await client.aclose()
            # Cached final URL zwrócił error (np. CDN signed-URL expired, 403/410),
            # invaliduj cache i daj mobile retry przez fresh /resolve. Bez tego stale
            # cache trzymałby martwy CDN URL przez 30 min (TTL).
            if cached_target is not None and status in (401, 403, 404, 410):
                _redirect_cache_invalidate(original_target)
            return _upstream_error_response(status, ups_headers, target)

        # Pierwszy successful pass dla single-use targets (np. porntrex get_file):
        # cache resolved final URL (po follow_redirects). Następne range-requesty
        # pójdą direct w CDN URL, get_file nie dostaje drugiego hita.
        if cached_target is None:
            final_url = str(upstream.url)
            if final_url != original_target:
                _redirect_cache_put(original_target, final_url)

        ct = (upstream.headers.get("content-type") or "").lower()
        if path_suggests_m3u8 or "mpegurl" in ct:
            # Manifest content, buffer fully, rewrite, return as m3u8.
            body = await upstream.aread()
            await upstream.aclose()
            await client.aclose()
            try:
                rewritten = _rewrite_m3u8(body.decode("utf-8", errors="replace"),
                                          base_url=str(upstream.url), referer=referer)
            except Exception as e:
                log.warning("m3u8 rewrite failed for %s: %s", target, e)
                raise HTTPException(status_code=502, detail="manifest rewrite failed") from e
            return Response(
                content=rewritten,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-store"},
            )

        out_headers = _with_cast_cors(
            {k: v for k, v in upstream.headers.items() if k.lower() not in HOP_BY_HOP}
        )

        async def streamer():
            bytes_out = 0
            try:
                async for chunk in upstream.aiter_raw():
                    bytes_out += len(chunk)
                    yield chunk
            except httpx.TransportError as e:
                # Upstream CDN zerwał połączenie w trakcie streamu (peer closed before
                # full body, RemoteProtocolError, ReadError, timeout). Klient dostaje
                # uciętą odpowiedź i ponawia Range-requestem; to NIE jest bug aplikacji.
                # Bez tego wyjątek leci z generatora PO zwróceniu StreamingResponse, omija
                # outer try/except i ląduje w Sentry jako unhandled (GOON-Y 2026-06-11).
                log.info(
                    "proxy upstream dropped %s after %d bytes: %s",
                    target, bytes_out, type(e).__name__,
                )
            finally:
                await upstream.aclose()
                await client.aclose()

        return StreamingResponse(
            streamer(),
            status_code=upstream.status_code,
            headers=out_headers,
            media_type=upstream.headers.get("content-type", "application/octet-stream"),
        )
    except HTTPException:
        await client.aclose()
        raise
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout) as e:
        # CDN connect failure / timeout, transient, log na INFO (nie ERROR do Sentry).
        # Zwracamy 503 zamiast 502 + Retry-After, mobile może retry-ować bez panic.
        await client.aclose()
        log.info("proxy connect/timeout for %s: %s", target, e)
        return Response(
            content=f"upstream unreachable: {type(e).__name__}",
            status_code=503,
            headers={"Retry-After": "5"},
            media_type="text/plain",
        )
    except Exception as e:
        await client.aclose()
        log.warning("proxy failed for %s: %s", target, e)
        raise HTTPException(status_code=502, detail=f"proxy error: {e}") from e


def _upstream_error_response(
    status: int,
    upstream_headers: dict,
    target: str,
) -> Response:
    """Mapuje upstream HTTP error na nasz response.

    Rationale per status:
      - **429 Too Many Requests**: CDN rate-limit (np. fpo.xxx gdy proxy hammeruje
        get_file/). Pass-through 429 + Retry-After żeby mobile zrobiło backoff.
        Log INFO (nie ERROR), to expected behavior CDN-a, nie nasz bug.
      - **404/410**: video deleted/expired token. Pass-through żeby player wiedział.
      - **5xx upstream**: pochodzi z CDN-a, nie z naszego kodu. Log INFO.
      - **inne 4xx**: 502 (i Sentry warn), może być nasza wina (bad referer itp.).
    """
    retry_after = upstream_headers.get("retry-after") or upstream_headers.get("Retry-After")
    if status == 429:
        log.info("proxy upstream 429 for %s (Retry-After=%s)", target, retry_after)
        return Response(
            content="upstream rate limited",
            status_code=429,
            headers={"Cache-Control": "no-store", "Retry-After": str(retry_after or "10")},
            media_type="text/plain",
        )
    if status in (404, 410):
        log.info("proxy upstream %d for %s", status, target)
        return Response(
            content=f"upstream {status}",
            status_code=status,
            media_type="text/plain",
        )
    if 500 <= status < 600:
        # CDN-side error (np. Cloudflare 523, origin unreachable). Pass-through
        # 502 ale log INFO bo to nie nasza wina.
        log.info("proxy upstream %d for %s", status, target)
        return Response(
            content=f"upstream {status}",
            status_code=502,
            headers={"Retry-After": "5"},
            media_type="text/plain",
        )
    if status in (401, 403):
        # WYGASŁY/NIEWAŻNY PODPIS, nie awaria hosta. Przepuszczamy prawdziwy kod zamiast
        # mapować na 502, z dwóch powodów:
        #
        #  1. Diagnostyka. `playback_events.error_detail` bierze się z komunikatu
        #     ExoPlayera („Response code: 502"), więc dopóki mapowaliśmy wszystko na 502,
        #     w telemetrii nie dało się odróżnić „CDN padł" od „token wygasł". Zgłoszenie
        #     7f2234eb („samo wideo działa a aplikacja zgłasza problem z hostem") to
        #     dokładnie ta dwuznaczność: dla usera źródło wygląda na zepsute, a wystarczy
        #     świeży resolve.
        #  2. Sentry. Wygaśnięcie podpisanego URL-a jest NORMALNE (te CDN-y dają tokeny
        #     na minuty), a raise robił z tego wyjątek „może nasz bug" i zaśmiecał alerty.
        #
        # Cache i tak jest tu invalidowany wyżej (401/403/404/410), więc kolejny resolve
        # dostanie świeży URL.
        log.info("proxy upstream %d (wygasly podpis?) for %s", status, target)
        return Response(
            content=f"upstream {status}",
            status_code=status,
            media_type="text/plain",
            headers={"Cache-Control": "no-store"},
        )
    # Pozostałe 4xx (400/405/451…) nadal jako 502 + wyjątek: tego NIE spodziewamy się
    # od poprawnie zbudowanego requestu, więc chcemy o tym wiedzieć w Sentry.
    raise HTTPException(status_code=502, detail=f"upstream {status}")
