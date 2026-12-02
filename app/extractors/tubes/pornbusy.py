"""pornbusy.com, dispatch po hosterze z `itemprop="embedURL"`.

Katalog jest rozproszony po hosterach (próbka 120 scen): ~41% loadvid,
~20% rodzina seekplayer (av.ezplayer.me / av.seeks.cloud / 4k.upn.one /
4k.player4me.vip, objęte poszerzonym `_HOST_RE` silnika), ~8% zpi.cx,
~12% upload18 (token z wbitym `i=<ip>/24` = IP-bound), reszta ogon.

Obsługujemy trzy pierwsze (~69% katalogu):
  - loadvid  → manifest przez POST, marker `manifest_producer` (patrz hosters/loadvid.py)
  - seekplayer → istniejący silnik (ten sam AES key/IV)
  - zpi.cx   → `embedURL` JEST plikiem wideo (mimo `.webm` w nazwie to mp4);
               zweryfikowane: Range 206 `video/mp4`, bez Referera, bez tokena

upload18 oddajemy jako embed (type='hoster') do telefonu: resolve na VPS wymusiłby
proxowanie CAŁEGO wideo (token IP-bound), co łamie zasadę no-video-proxy. Ogon probuje
generyczny rozpakowywacz (nizej), a gdy ten nic nie da, odtwarzacz idzie do telefonu
(od 1.12.2026, klony vidary na losowych domenach). Wpisy z Fluid Playerem maja plik w
`<video><source>` na stronie.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

from app.extractors._fetch import _DEFAULT_IMPERSONATE, fetch_tube_html
from app.extractors._models import StreamSource
from app.extractors.hoster import extract_stream_from_hoster
from app.extractors.hosters import loadvid, seekplayer_engine
from app.extractors.tubes._embed_iframe import _IP_BOUND_CDN_RE

log = logging.getLogger(__name__)

_BASE = "https://pornbusy.com"
_EMBED_RE = re.compile(r'itemprop="embedURL"\s+content="([^"]+)"', re.IGNORECASE)
_IFRAME_RE = re.compile(r'<iframe[^>]+src="([^"]+)"', re.IGNORECASE)
_ZPI_HOST_RE = re.compile(r"^(?:[a-z0-9]+\.)?zpi\.cx$", re.IGNORECASE)
# Hostery z tokenem wiazanym z IP pobierajacego (upload18: `i=<ip>/24`). Adres wybity na VPS
# telefon dostaje 403, wiec cale wideo szloby przez /proxy; oddajemy embed telefonowi.
_IP_BOUND_HOST_RE = re.compile(r"(?:^|\.)upload18\.[a-z]{2,6}$", re.IGNORECASE)
# Ten sam slad w adresie od nieznanego hostera: IP w parametrze tokenu.
_IP_IN_TOKEN_RE = re.compile(r"[?&/]i=\d{1,3}(?:\.\d{1,3}){3}\b")
# embedURL bedacy samym plikiem (cdn.save.moe/sNN/<id>.webm -> 302 na sNN.amvideo.cfd).
_MEDIA_PATH_RE = re.compile(r"\.(?:webm|mp4|m4v|mov)$", re.IGNORECASE)
# Od ok. 28.11.2026 czesc wpisow ma Fluid Playera: embedUrl wskazuje jego skrypt
# (cdn.fluidplayer.com/.../fluidplayer.min.js), a plik siedzi w `<video><source src>` na stronie
# (vf.zpi.cx). Skrypt szedl do generycznego hostera i resolve dawal pusto.
_VIDEO_SOURCE_RE = re.compile(r'<video\b[^>]*>\s*<source\b[^>]*\bsrc="([^"]+)"', re.IGNORECASE)
_PLAYER_SCRIPT_RE = re.compile(r"\.js$", re.IGNORECASE)


def _embed_for_phone(embed: str, host: str, page_url: str) -> StreamSource:
    label = host.removeprefix("www.").split(".")[0] or None
    return StreamSource(link=embed, type="hoster", quality=label, referer=page_url)


def _media_location(url: str, *, timeout: float) -> str | None:
    """Adres pliku po przekierowaniach, bez pobierania (stream + Range). None, gdy pod
    adresem nie ma wideo albo serwer nie odpowiada."""
    from curl_cffi import requests as cf

    try:
        r = cf.Session(impersonate=_DEFAULT_IMPERSONATE).get(
            url, timeout=timeout, allow_redirects=True, stream=True,
            headers={"Referer": _BASE + "/", "Range": "bytes=0-1"},
        )
        status, final, ctype = r.status_code, str(r.url), r.headers.get("content-type") or ""
        r.close()
    except Exception as e:
        log.info("pornbusy: plik %s nie odpowiada: %s", url, e)
        return None
    if status not in (200, 206) or ctype.startswith("text/"):
        log.info("pornbusy: %s to nie plik wideo (status=%s, %s)", url, status, ctype)
        return None
    return final


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    html_text = fetch_tube_html(page_url, timeout=timeout)
    m = _EMBED_RE.search(html_text) or _IFRAME_RE.search(html_text)
    embed = m.group(1).strip() if m else ""
    if not embed or _PLAYER_SCRIPT_RE.search(urlparse(embed).path):
        source = _VIDEO_SOURCE_RE.search(html_text)
        embed = source.group(1).strip() if source else ""
    if not embed:
        log.info("pornbusy: no embedURL/iframe on %s", page_url)
        return None
    if embed.startswith("//"):
        embed = "https:" + embed

    if loadvid.matches(embed):
        return loadvid.extract(embed, timeout=timeout)

    if seekplayer_engine.matches(embed):
        sources = seekplayer_engine.extract(embed, timeout=timeout)
        if not sources:
            return None
        player_origin = f"https://{urlparse(embed).hostname}/"
        out: list[StreamSource] = []
        for s in sources:
            raw = dict(s.raw or {})
            raw["proxy_no_verify"] = True
            out.append(
                StreamSource(
                    link=s.link,
                    type=s.type or "m3u8",
                    quality=s.quality,
                    # Referer = origin PLAYERA, nie strony (jak przy galaxyporn:
                    # z Refererem strony CDN zwraca 403).
                    referer=s.referer or player_origin,
                    raw=raw,
                )
            )
        return out

    host = (urlparse(embed).hostname or "").lower()
    if _ZPI_HOST_RE.match(host):
        # embedURL to bezpośrednio plik (rozszerzenie `.webm` myli, to mp4).
        return [
            StreamSource(
                link=embed,
                type="mp4",
                raw={"mobile_direct_ok": True},
            )
        ]

    # Serwis dosypuje nowych hosterow: probka 10 najswiezszych scen (2026-08-21) dala
    # morencius.com 4, cdn.loadvid.com 4, playmate.to 1, upload18 1. Morencius to zwykly
    # JWPlayer z P.A.C.K.E.R.-em i HLS-em, bez Turnstile, wiec radzi sobie z nim nasz
    # generyczny rozpakowywacz bez zadnych zmian (sprawdzone: oddaje gotowy master.m3u8).
    # Probujemy go dla KAZDEGO nieznanego hostera zamiast od razu poddawac: gorszy
    # przypadek to None, czyli dokladnie to, co bylo wczesniej. Poza hosterami z tokenem
    # z IP: tam embed idzie do telefonu (przeglad kodu 2.11.2026).
    if _IP_BOUND_HOST_RE.search(host):
        return [_embed_for_phone(embed, host, page_url)]
    if _MEDIA_PATH_RE.search(urlparse(embed).path):
        # Generyczny hoster pobieral taki plik jak strone: ok. 430 MB do pamieci i ok. 50 s
        # regexow po nim (2.11.2026), a wynik i tak byl adresem po przekierowaniu.
        final = _media_location(embed, timeout=min(timeout, 15.0))
        return [StreamSource(link=final, type="mp4")] if final else None
    try:
        # 15 s: pobranie ramki i yt-dlp na koncu maja kazde swoj timeout, a API czeka 40 s.
        link = extract_stream_from_hoster(embed, referer=page_url, timeout=min(timeout, 15.0))
    except Exception as e:
        log.info("pornbusy: generyczny hoster padl dla %s: %s", host, e)
        link = None
    # morencius daje HLS na CDN wiazacym token z siecia VPS-a (acek-cdn, dramiyos-cdn): telefon
    # dostawal 403 i cale wideo szlo przez proxy (3.11.2026).
    if link and (_IP_IN_TOKEN_RE.search(link) or _IP_BOUND_CDN_RE.search(link)):
        log.info("pornbusy: %s daje adres zwiazany z IP, embed dla telefonu", host)
        return [_embed_for_phone(embed, host, page_url)]
    if link:
        log.info("pornbusy: %s rozwiazany generycznym hosterem", host)
        return [StreamSource(link=link, type="m3u8" if ".m3u8" in link else "mp4")]

    # Nieznany hoster: odtwarzacz dla telefonu zamiast pustego wyniku. Od 11.2026 to glownie
    # klony vidary na losowych domenach (gosbagotui, oisauh, sufgbva, gobsao8u: JWPlayer ze
    # zrodlami z /api/ szyfrowanymi pako + crypto-js), ktorych VPS nie rozpakuje, a WebView
    # telefonu gra vidare w 95% (yourdailypornmovies, freeomovie). Wczesniej pusty wynik
    # dawal "extractor returned nothing" (przeglad zrodel 30.11).
    log.info("pornbusy: nieznany hoster %s, embed dla telefonu (%s)", host, page_url)
    return [_embed_for_phone(embed, host, page_url)]
