"""Generic embed-iframe stream extractor.

Wzorzec stosowany przez większość aggregator tubes (latestpornvideo, xmoviesforyou,
watchporn, siska, porn4days, porndish, xxxfreewatch, latestleaks, mypornerleak,
porndittcom, fpoxxx, hdporn92, sxyland, 0dayxx, ...):

  1. Fetch page HTML
  2. Znajdź `<iframe src=...>` wskazujący na hoster (StreamWish/doodporn/luluvdo/
     mediafire/sdefx/playmogo/...). Iframe path moze być `/e/<id>`, `/embed/<id>`,
     `/video/embed/<id>` LUB goły slug `/<id>` (sdefx.cloud, niektóre playmogo).
  3. Filtruj iframe-y reklamowe (ad domains + `?key=`, `?idzone=` parametry).
  4. Spróbuj `extract_stream_from_hoster` (P.A.C.K.E.R. unpack JWPlayer) → m3u8/mp4.
  5. Jeśli nie wyciągnęło URL (CAPTCHA, multi-step JS, anti-bot), fallback do
     hoster type, mobile otworzy w WebView, hoster JS sam zrobi swoje.

`referer` dla hoster fetchu to `https://<page_host>/`, komputujemy automatycznie
z `page_url`, więc rejestrujemy ten sam extractor pod wieloma sitetag-ami bez
osobnych config'ów.
"""
from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import urlparse

from app.extractors._fetch import (
    _DEFAULT_IMPERSONATE,
    _DEFAULT_UA,
    _html_proxy,
    _new_session,
    fetch_tube_html,
)
from app.extractors._models import HosterDead, StreamSource
from app.extractors.lulu import live_lulu_url
from app.extractors.hoster import (
    MIXDROP_EMBED_RE,
    direct_hls_hoster,
    extract_stream_from_hoster,
)

log = logging.getLogger(__name__)

# Budzet calej ekstrakcji (przeglad kodu 2.11.2026). API czeka 40 s, a mypornerleak ma do
# 7 odtwarzaczy, kazdy po 60 s pobrania i drugie tyle yt-dlp: resolve trwal minutami.
# Ramki, na ktore nie starczylo czasu, ida do telefonu jako hoster. Ostatnia ramka moze
# przekroczyc budzet o kilka sekund (kilka zapytan w hosterze), stad zapas do 40 s.
_BUDGET_SEC = 25.0
_CANDIDATE_TIMEOUT = 8.0
_MIN_CANDIDATE_SEC = 3.0


# Każdy iframe na stronie, szeroki match. Filtrowanie reklamowych zachodzi niżej.
# Generic TLD `[a-z]{2,8}` żeby pokryć egzotyczne hosting domains (.yt, .ws, .li,
# .stream, .pro, .cloud, .live).
ANY_IFRAME_RE = re.compile(
    r'<iframe[^>]+src=["\'](?P<url>(?:https?:)?(?://)?[a-z0-9.-]+\.[a-z]{2,8}/[^"\']+)',
    re.IGNORECASE,
)

# Path patterns for "this is a player embed", covers most hoster URL shapes:
#   /e/<id>, /embed/<id>, /video/embed/<id>           → StreamWish, doodporn, dood.yt, luluvdo
#   /embed-<id>(.html)?                                → xtapes.porn, niektóre stare hosty
#   /player/<id>(.php)?(?...)?                         → xtremestream.xyz, niektóre custom hosty
#   /v/<id>, /watch/<id>                               → emergency catch, niektóre tubes
PLAYER_PATH_RE = re.compile(
    r'/(?:e|embed|video/embed|v|watch|t|f|d|stream)/[a-zA-Z0-9_\-]+'
    r'|/embed-[a-zA-Z0-9_\-]+'
    r'|/player(?:/[a-zA-Z0-9_/.\-]+)?',
    re.IGNORECASE,
)

# Bare-slug player path (sdefx.cloud, niektóre playmogo): single path segment after host,
# alphanumeric + dash. Żadnego `/folder/file` ani query stringa, to wykrycie hosterów
# które nie używają standardowego `/e/<id>` patternu.
BARE_SLUG_PATH_RE = re.compile(r'^/[a-zA-Z0-9_\-]{4,}/?$')

# Ad iframes, domeny reklam + parametry (idzone, key=), odsiewamy nawet jeśli mają
# inne path patterns. Lista ze stron które rzeczywiście aggregator tubes serwują.
AD_DOMAIN_RE = re.compile(
    r'(?:willingcease|propellerads|popads|popcash|trafficstars|exoclick|adsterra|'
    r'happyleafmotion|adskeeper|hilltopads|juicyads|trafficjunky|adblade|'
    # Cam-widget / smartpop / pop-under sieci embed'owane przez aggregator tubes
    # (porndish→mavrtracktor, xmoviesforyou→adtng+bluetrafficstream). Brak ich w
    # liście powodował że `raw_iframes_count` rosło → fall-through do "all blacklisted"
    # → None zamiast page-as-hoster fallback (WebView na page'a aggregatora).
    r'mavrtracktor|adtng|bluetrafficstream|smartpop|chaturbate|stripchat|streamate|'
    r'mypornclub|cdntrafficstars|trafficfactory|popcrn|popmyads|adcash)\.[a-z]{2,8}',
    re.IGNORECASE,
)
AD_QUERY_RE = re.compile(r'[?&](?:idzone|adkey|key|aff_id|adsrc)=', re.IGNORECASE)

# Direct stream URLs na page, niektóre aggregator tubes (porn4days, xmoviesforyou)
# wstawiają full mp4/m3u8 URL bezpośrednio w HTML/JS (download link, video.js source,
# JWPlayer config). Skanujemy je przed iframe processing, direct URL > iframe wymagający
# WebView. Wymagamy że path zawiera quality marker (`<digits>p.mp4`) lub `.m3u8` żeby
# uniknąć false-positives z thumbnail/preview generation endpoints.
_DIRECT_MP4_RE = re.compile(
    r'(?P<url>https?://[a-zA-Z0-9.\-]+\.[a-z]{2,8}(?:/[^"\'\s<>]+)?/[^"\'\s<>]*?'
    r'(?:480p|720p|1080p|2160p|360p|240p|144p)[^"\'\s<>]*\.mp4(?:\?[^"\'\s<>]*)?)',
    re.IGNORECASE,
)
_DIRECT_M3U8_RE = re.compile(
    r'(?P<url>https?://[a-zA-Z0-9.\-]+\.[a-z]{2,8}/[^"\'\s<>]+?\.m3u8(?:\?[^"\'\s<>]*)?)',
    re.IGNORECASE,
)

# Hosty którym `_DIRECT_*_RE` regex matchuje (URL kończy się .mp4 z quality
# marker w path) ALE które NIE serwują direct stream:
#   1. File hosters (rapidgator/k2s/mediafire/...), file storage, premium auth gate
#      Pattern: `https://rapidgator.net/file/<hash>/scene.1080p.mp4`, to download URL,
#      mobile dostaje login page (HTML), nie video.
#   2. Embed page'y z mp4-suffix path (playmogo/dood/filemoon /d/<id>/<filename>.mp4),
#      faktycznie HTML embed page, CAPTCHA-walled.
# Bez filter Stage 0.5 zwracał tę URL jako type=mp4 i ExoPlayer dostawał HTML zamiast
# video → black screen / playback failed.
_NOT_DIRECT_STREAM_RE = re.compile(
    r'(?:'
    r'rapidgator\.net|rg\.to|k2s\.cc|keep2share|nitroflare|turbobit|hexupload|'
    r'1fichier|uploaded\.(?:net|to)|ul\.to|mega\.(?:co\.)?nz|mediafire|fastleech|'
    # DoodStream rebrand /d/ download pages (HTML, not mp4)
    r'playmogo\.|d0000d|dooood|d0o0d|do0od|do7go|doodstream|doodporn|dood\.(?:la|li|ws|so|to|watch|work|yt|re)|'
    # File hide embed pages
    r'streamhide|vidhide|filemoon|kerapoxy|moonseries'
    r')',
    re.IGNORECASE,
)

# JS-defined server URLs, niektóre aggregator tubes (porn4days) trzymają backup
# hosterów w JavaScript variables, a iframe renderuje tylko pierwszy. Reszta jest
# dostępna przez clickable "Server 2"/"Server 3" buttons które JS-em swapują src
# iframe'a. Pattern: `const SERVER<N>_URL = "https://..."` lub `var server<N> =`.
# Dla nas to są dodatkowe iframe URLs które trzeba zebrać jak inne, extract_stream_from_hoster
# spróbuje je rozpakować, a fallback to type=hoster dla mobile WebView.
_JS_SERVER_URL_RE = re.compile(
    r'(?:const|let|var)?\s*(?:SERVER\d+_URL|server\d+(?:_url)?|src\d+|stream_?\d+|video_?\d+)\s*=\s*'
    r'["\'](?P<url>https?://[^"\']+)["\']',
    re.IGNORECASE,
)

# Anchor-href hoster links, xmoviesforyou pattern: scene page nie ma <iframe> playera,
# tylko serię `<a href="https://playmogo.com/d/...">MIXDROP</a>` download buttons.
# Match na anchor wskazujący na typowe hoster domeny, daje fallback gdy brak iframe.
_ANCHOR_HOSTER_RE = re.compile(
    r'<a\s+[^>]*href=["\'](?P<url>https?://(?:'
    # Domena jest ponizej, stad samo `dood` i `hqq`. Bylo `dood\.[a-z]+`, czyli wymagalo
    # "dood.to.xx/": wpisy xmoviesforyou tylko z dood.to dawaly pusty wynik (4.11.2026).
    r'playmogo|luluvid|doodporn|doodstream|dood|streamtape|streamta\.pe|'
    r'filemoon|emturbovid|streamwish|sdefx|veev|turbovidhls|gounlimited|iceyfile|hlswish|'
    r'mi+xdrop|m1xdrop|mxdrop|voe|vidoza|mediafire|asnwish|obeywish|streamruby|hqq|'
    r'feurl|streamhide|krakenfiles|earnvids|jollytuna|peekvids|playerwish'
    r')\.[a-z]{2,8}/[^"\']+)["\']',
    re.IGNORECASE,
)
# Przyciski mixdropa (xmoviesforyou) linkuja strone pliku `/f/<id>`; P.A.C.K.E.R. z adresem
# mp4 jest tylko na stronie playera `/e/<id>` (z `/f/` resolver dostawal pusto).
_MIXDROP_FILE_RE = re.compile(r"^(https?://(?:www\.)?(?:mi+xdrop|m1xdrop|mxdrop)\.[a-z]+)/f/", re.IGNORECASE)
# mixdrop.co nie dziala (1.12.2026: strona zastepcza bez odtwarzacza, telefon dostawal
# "no_video_url" 7-11 razy dziennie na starych wpisach xmoviesforyou), ten sam plik gra pod
# mixdrop.ag, ktory przekierowuje na aktualna domene mixdropa.
_MIXDROP_DEAD_HOST_RE = re.compile(r"^(https?://)(?:www\.)?mixdrop\.co/", re.IGNORECASE)

# Iframe src ukryty w escape'owanym JS string literal, porndish pattern:
#   `const doodstreamContent = "<iframe ... src=\"https://playmogo.com/e/xyz\" ...></iframe>";`
# Server-side widzimy tylko pusty `<div id="iframeHolder">` (iframe wstrzykuje się JS-em
# po kliknięciu "Video Player 1" button). Match na `src=\"<url>\"` w raw HTML source,
# `\"` to backslash-quote z JSON-style escape'owania, `\/` to backslash-slash.
# Po match'u czyścimy `\/` → `/` w captured URL.
_JS_ESCAPED_IFRAME_SRC_RE = re.compile(
    r'src=\\"(?P<url>https?:[^"]+?)\\"',
    re.IGNORECASE,
)
# Data attribute pattern (mypornerleak's `data-embed="https://cdnstream.top/e/..."`).
# Tube renderuje `<div class="iframeholder" data-embed="...">` + JS które po user click
# wstawia iframe ze stored URL'em. Bez tego nasz ANY_IFRAME_RE widzi tylko pusty
# holder + ad iframes → falls back na page-as-hoster (mobile WebView na aggregator
# stronę = full-screen ad redirect, bug-report f1a01585 2026-05-17).
_DATA_EMBED_RE = re.compile(
    r'data-embed=["\'](?P<url>(?:https?:)?(?://)?[a-z0-9.-]+\.[a-z]{2,8}/[^"\']+)',
    re.IGNORECASE,
)
# Przyciski odtwarzaczy mypornerleak („Player 01..07"). Gdy wszystkie maja pusty
# data-embed, wpis nie ma filmu: WebView na stronie lapal wtedy reklame jako film,
# a telemetria liczyla to jako sukces (zgloszenie f05f062f, ok. 5% wpisow w probce
# 2026-10-26).
_PLAYER_TAB_RE = re.compile(
    r"class=[\"'][^\"']*change-video[^>]*data-embed=[\"'](?P<url>[^\"']*)[\"']",
    re.IGNORECASE,
)
# Odtwarzacze mypornerleak od 19.11.2026: przyciski maja tylko `data-player="player1"`, a
# adres ramki zwraca dopiero `POST /wp-json/kau/v1/stream` z `{"id": <post>, "p": <klucz>}`
# i naglowkiem X-WP-Nonce ze strony (odpowiedz `{"u": "<ramka>"}`). Bez tego natywnie
# gralo 13% odtworzen zamiast 94% (GOON-CT), reszta szla do WebView na stronie.
_KAU_CFG_RE = re.compile(r"const kauCfg=(?P<cfg>\{[^}]*\})")
_KAU_POST_RE = re.compile(r'id=["\']kauvideo["\'][^>]*data-post-id=["\'](?P<id>\d+)')
_KAU_PLAYER_RE = re.compile(r'class=["\'][^"\']*change-video[^>]*data-player=["\'](?P<key>[^"\']+)')
# Reklama w miejscu odtwarzacza. Wpisy latestpornvideo z 2020-2021 maja zamiast playera
# ramke blubberlog.com ("Anonymous Proxy detected"), filmu nie ma (GOON-99). Ramka ma
# `?key=`, wiec odpadala jako reklama, a resolve dawal None: 503 przy kazdym kliknieciu
# i zrodlo nigdy nie umieralo (3.11.2026).
_AD_AS_PLAYER_RE = re.compile(r"(?:^|//|\.)blubberlog\.com(?:[:/?]|$)", re.IGNORECASE)

# Blacklista hosterów, wyłączamy je z fallbacku iframe→hoster (WebView). Dwie kategorie:
#
# 1) Dead, w 100% przypadków zwracają 403/404/CAPTCHA, mobile pokazuje czarny ekran.
#    xtapes.porn → 301 → camcaps.to → 403 (zmigrowane 2026-04, infrastruktura zniknęła).
#
# 2) Malware, działają, ale serwują drive-by downloads (.reg/.exe/.msi) i pop-unders
#    przez chain reklamowy. yt-dlp odmawia ich ekstrakcji (oznaczone jako piracy), więc
#    nie ma mode'u "direct mp4 do ExoPlayera bez WebView", jedyna opcja to WebView,
#    a WebView pozwala JS-owi hostera ściągnąć user execu plik. Bezpieczniej wyciąć je
#    całkowicie i pokazać user'owi page_url aggregator tube'a (rzadziej malicious niż
#    sam hoster). User nadal może tam wybrać alt player jeśli istnieje.
#    streamtape.com, notorious dla drive-by .reg downloads (zgłoszone 2026-05-07
#    porn4days.pw → streamtape.com/e/<id> → popup + ściąganie .reg).
# Hostname boundary: `(?:^|//|\.)` PRZED domain + `/` PO żeby `/filemoon.html`
# w path nie matchował, tylko prawdziwy hostname (`https://filemoon.to/...` lub
# `cdn.filemoon.to/...`). Bez tego DEAD_HOSTER_RE potencjalnie false-positive
# blacklistował legit URL-e z fragmentami w ścieżce (code-review #17).
DEAD_HOSTER_RE = re.compile(
    r'(?:^|//|\.)'
    r'(?:'
    # camcaps.to dead. xtapes.porn ZNIESIONE 2026-05-15 (Chrome DevTools verify:
    # → reelshdd.com/<id>.mp4 z residential IP = działa, tylko VPS blocked).
    r'camcaps\.to'                                                         # dead
    r'|streamtape\.[a-z]+|streamta\.pe|streamtap\.com|streamcrypt\.net'    # malware
    r'|scloud\.ninja|stape\.fun|tapecontent\.net|streamtapeadblock\.[a-z]+'  # streamtape mirrors
    r'|openload\.co|openload\.io|oload\.[a-z]+'                            # openload (offline od 2019)
    # filemoon, NIE jest na blacklist. ~2026-05 rebrand na SPA "Byse Frontend"
    # zabił stary P.A.C.K.E.R.-JWPlayer embed (stąd wcześniejsze błędne uznanie
    # za "globalny shutdown"), ale video żyje za prywatnym JSON API. RE 2026-05-22:
    # POST /api/videos/<code>/embed/playback {"fingerprint":{}} → AES-256-GCM →
    # m3u8. URL jest IP-bound, więc resolver MUSI iść z urządzenia użytkownika:
    # filemoon przelatuje jako type='hoster' → mobile/src/lib/filemoonHoster.ts.
    r')'
    r'(?:[:/]|$)',  # port, path, lub end-of-string
    re.IGNORECASE,
)

# CAPTCHA-walled hosterzy, DoodStream variants serwują 5KB Cloudflare Turnstile
# challenge response na server-side requests z VPS IP. Na phone (T-Mobile/PLAY)
# czasem przechodzi, mobile-side resolver (mobile/src/lib/doodstream.ts) ma szansę.
# ALE: gdy scene ma alt-hostera (np. luluvid, filemoon), tamten zazwyczaj nie ma
# CAPTCHA gate → ExoPlayer odpala bezpośrednio. Sortujemy więc DoodStream NA KONIEC
# listy, Stage 1 (server-side extract) i Stage 2 (mobile hoster picker) tryują
# najpierw clean hosty, fallback na Dood. Wzorzec sync z mobile/src/lib/doodstream.ts.
CAPTCHA_HOSTER_RE = re.compile(
    r'(?:'
    r'(?:playmogo|doodstream|doodporn|ds2play|ds2video|d000d|d0o0d|do0od|do7go|dooood|d0000d)\.[a-z]{2,8}'
    r'|dood\.(?:la|li|ws|so|to|watch|work|yt|re)'
    r')',
    re.IGNORECASE,
)

# IP-BOUND CDN URLs, stream URLs które bindują się do requester IP (VPS resolve
# → mobile 403). Stage 1 server-side ekstrakta `extract_stream_from_hoster` zwraca
# tę URL, ale mobile direct nie pobierze. Lepiej dropować mp4/m3u8 wynik i upaść
# na hoster fallback (mobile WebView wyciągnie URL z phone IP/session).
#
# Bandwidth cost (public release): te tubes by szli całością przez VPS proxy.
# Skip ich z Stage 1 → mobile WebView → 0 VPS bandwidth.
_IP_BOUND_CDN_RE = re.compile(
    r"\b(?:"
    r"premilkyway\.com"     # latestpornvideo
    r"|tnmr\.org"           # mypornerleak (legacy CDN)
    r"|acek-cdn\.com"       # mypornerleak (current CDN, shared KVS infra)
    # xtremestream.xyz (perverzija), `player/xs1.php?data=` to NIE direct mp4 tylko
    # IP-bound player endpoint (403 cross-IP z VPS). Stage 1 zwracał go jako type=mp4
    # → natywny player ładował HTML-player w nieskończoność (reports 06-24 "perverzija
    # nie działa"/"loading w nieskończoność"). Skip → hoster fallback: WebView ładuje
    # index.php playera z residential IP telefonu, xs1.php gra w jego sesji.
    r"|xtremestream\.[a-z]{2,8}"
    r"|dramiyos-cdn\.com"   # morencius (mypornerleak, pornbusy), 403 z innego IP (3.11.2026)
    r")\b"
    # Ta rodzina CDN zmienia domeny (tnmr, acek-cdn, dramiyos-cdn), a adres ma zawsze
    # `/hls2/.../master.m3u8?t=..&i=..&asn=` (wiazanie z siecia pobierajacego). Sam
    # parametr asn= lapie kolejna domene, zanim trafi do listy.
    r"|[?&]asn=",
    re.IGNORECASE,
)


# filemoon "Byse" na POST /playback odpowiada `428 {"error":"captcha_required"}`, takze
# telefonom: 323 na 323 proby resolvera w apce przez 7 dni do 2026-11-02, bez ani jednego
# sukcesu od co najmniej 3.10. Zostaje mu tylko WebView z captcha, wiec idzie na koniec
# jak Dood (zgloszenie 9c1794e3: mypornerleak dawal bysezoxexe przed luluvids).
_FILEMOON_RE = re.compile(
    r"(?:^|//|\.)(?:filemoon|kerapoxy|lvturbo|emturbovid|bysezoxexe|bysezejataos|moonseries)\.[a-z]{2,4}/",
    re.IGNORECASE,
)


def _hoster_priority(url: str) -> int:
    """Niższa wartość = wcześniej w liście. Hosty z captcha (Dood, filemoon) na końcu."""
    if CAPTCHA_HOSTER_RE.search(url) or _FILEMOON_RE.search(url):
        return 1
    return 0


def _bound_to_server(url: str) -> bool:
    """Adres, ktorego telefon nie zagra wprost: CDN wiazacy token z IP pobierajacego albo
    KVS get_file, ktorego token jest z sesji (ciasteczek) pobierajacego na VPS."""
    return bool(_IP_BOUND_CDN_RE.search(url)) or "/get_file/" in url.lower()


# Wpis mypornerleak bez przyciskow odtwarzaczy w HTML: motyw ma skrypt kau (`kauCfg`), ale
# strona nie ma `#kauvideo` (stare wpisy, ok. 22% w probce 24.11.2026). API i tak zwraca ramki
# dla numeru wpisu z linku REST (`/wp-json/wp/v2/posts/<id>`) i kluczy player1, player2...
# Bez tego ekstraktor oddawal sama strone, a WebView gral reklame i liczyl ja jako sukces
# (zgloszenia d0b7f808 i f2fe6e20, 22-23.11.2026).
_KAU_REST_POST_RE = re.compile(r"/wp-json/wp/v2/posts/(?P<id>\d+)")
_KAU_DEFAULT_KEYS = tuple(f"player{i}" for i in range(1, 6))


def _kau_player_urls(page_html: str, page_url: str, deadline: float) -> list[str] | None:
    """Adresy ramek z API odtwarzaczy mypornerleak (`_KAU_CFG_RE`). None, gdy strona nie ma
    takiego odtwarzacza albo API nie odpowiedzialo; pusta lista, gdy odpowiedzialo bez adresu
    dla kazdego przycisku (strona pisze wtedy "No video source available")."""
    cfg_m = _KAU_CFG_RE.search(page_html)
    post_m = _KAU_POST_RE.search(page_html)
    keys = list(dict.fromkeys(m.group("key") for m in _KAU_PLAYER_RE.finditer(page_html)))
    if cfg_m and not post_m:
        # Wpis bez przyciskow: numer z linku REST, klucze po kolei. Klucz bez odtwarzacza daje
        # 404 i nie liczy sie jako odpowiedz, wiec pusta lista (wpis bez filmu) z tej drogi
        # nie wyjdzie.
        post_m = _KAU_REST_POST_RE.search(page_html)
        keys = keys or list(_KAU_DEFAULT_KEYS)
    if not (cfg_m and post_m and keys):
        return None
    try:
        cfg = json.loads(cfg_m.group("cfg"))
        api, nonce = cfg["api"], cfg["nonce"]
    except (ValueError, KeyError):
        return None
    from curl_cffi import requests as cf

    host = urlparse(page_url).hostname or ""
    headers = {
        "User-Agent": _DEFAULT_UA,
        "Accept": "*/*",
        "Content-Type": "application/json",
        "X-WP-Nonce": nonce,
        "Referer": page_url,
        "Origin": f"https://{host}",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Dest": "empty",
    }
    urls: list[str] = []
    answered = 0
    for key in keys:
        left = deadline - time.monotonic()
        if left < _MIN_CANDIDATE_SEC:
            break
        try:
            r = cf.post(
                api,
                data=json.dumps({"id": post_m.group("id"), "p": key}),
                headers=headers,
                impersonate=_DEFAULT_IMPERSONATE,
                timeout=min(_CANDIDATE_TIMEOUT, left),
            )
            data = r.json() if r.status_code == 200 else None
        except Exception as e:
            log.info("embed_iframe: kau api %s %s: %s", page_url, key, e)
            continue
        if not isinstance(data, dict):
            log.info("embed_iframe: kau api %s %s: HTTP %s", page_url, key, r.status_code)
            continue
        answered += 1
        if isinstance(data.get("u"), str) and data["u"].strip():
            urls.append(data["u"].strip())
    # Pusta lista znaczy "wpis bez filmu", wiec tylko gdy odpowiedzial kazdy przycisk.
    if not urls and answered < len(keys):
        return None
    return urls


# Odtwarzacz siska.tv od 30.11.2026: ten sam uklad `#kauvideo` z przyciskami `data-player`, ale
# bez `kauCfg`. Strona ma `window.__PLAYER_CFG__ = {api: '/api/stream.php', nonce: '...'}`, a
# ramke zwraca `POST api` z `{"postId": <wpis>, "player": <klucz>}` i naglowkiem X-Stream-Nonce
# (odpowiedz `{"url": "<ramka>", "nextNonce": "..."}`). Nonce jest jednorazowy i zwiazany z
# ciasteczkiem PHPSESSID strony, nie z IP, wiec strona i zapytania ida jedna sesja, a kolejny
# przycisk dostaje `nextNonce`. Z adresu VPS API daje wyzwanie Cloudflare (403), przez proxy ISP
# przechodzi (0,6 s). Bez tego resolve dawal None przy kazdej scenie (GOON-DS, 1.12.2026).
_STREAM_CFG_RE = re.compile(
    r"__PLAYER_CFG__\s*=\s*\{[^}]*?api:\s*['\"](?P<api>[^'\"]+)['\"][^}]*?"
    r"nonce:\s*['\"](?P<nonce>[0-9a-fA-F]+)['\"]"
)


def _stream_cfg_player_urls(page_html: str, page_url: str, deadline: float) -> list[str] | None:
    """Adresy ramek z API odtwarzaczy siska.tv (`_STREAM_CFG_RE`). Zwraca to samo co
    `_kau_player_urls`: None bez takiego odtwarzacza albo bez odpowiedzi API, pusta lista, gdy
    API odpowiedzialo dla kazdego przycisku, ale bez adresu."""
    post_m = _KAU_POST_RE.search(page_html)
    keys = list(dict.fromkeys(m.group("key") for m in _KAU_PLAYER_RE.finditer(page_html)))
    if not (_STREAM_CFG_RE.search(page_html) and post_m and keys):
        return None
    host = urlparse(page_url).hostname or ""
    session = _new_session(_html_proxy())
    # HTML w reku nie ma ciasteczka sesji (fetch_tube_html, albo strona z telefonu), a nonce
    # bez niego daje 404, wiec strona jeszcze raz ta sama sesja.
    try:
        page = session.get(
            page_url,
            headers={"User-Agent": _DEFAULT_UA, "Accept": "text/html,application/xhtml+xml"},
            timeout=max(min(_CANDIDATE_TIMEOUT, deadline - time.monotonic()), 1.0),
        )
        cfg_m = _STREAM_CFG_RE.search(page.text) if page.status_code == 200 else None
    except Exception as e:
        log.info("embed_iframe: stream api %s: strona: %s", page_url, e)
        return None
    if not cfg_m:
        log.info("embed_iframe: stream api %s: strona bez nonce (HTTP %s)", page_url, page.status_code)
        return None
    api = cfg_m.group("api")
    if api.startswith("/"):
        api = f"https://{host}{api}"
    nonce = cfg_m.group("nonce")
    urls: list[str] = []
    answered = 0
    for key in keys:
        left = deadline - time.monotonic()
        if left < _MIN_CANDIDATE_SEC:
            break
        try:
            r = session.post(
                api,
                data=json.dumps({"postId": int(post_m.group("id")), "player": key}),
                headers={
                    "User-Agent": _DEFAULT_UA,
                    "Accept": "*/*",
                    "Content-Type": "application/json",
                    "X-Stream-Nonce": nonce,
                    "Referer": page_url,
                    "Origin": f"https://{host}",
                },
                timeout=min(_CANDIDATE_TIMEOUT, left),
            )
            data = r.json() if r.status_code == 200 else None
        except Exception as e:
            log.info("embed_iframe: stream api %s %s: %s", page_url, key, e)
            continue
        if not isinstance(data, dict):
            # Nonce zuzyty albo wyzwanie: kolejne przyciski i tak by nie przeszly.
            log.info("embed_iframe: stream api %s %s: HTTP %s", page_url, key, r.status_code)
            break
        answered += 1
        nonce = data.get("nextNonce") or nonce
        if isinstance(data.get("url"), str) and data["url"].strip():
            urls.append(data["url"].strip())
    if not urls and answered < len(keys):
        return None
    return urls


def _hoster_fallbacks(iframe_urls: list[str], page_url: str, skip: set[str]) -> list[StreamSource]:
    """Ramki jako hoster (telefon otwiera je sam), na koncu strona jako ostatnia deska."""
    out: list[StreamSource] = []
    for u in iframe_urls:
        if u in skip:
            continue
        host_label = (urlparse(u).hostname or "").removeprefix("www.").split(".")[0] or None
        out.append(StreamSource(link=u, type="hoster", quality=host_label))
    page_host_label = (urlparse(page_url).hostname or "").removeprefix("www.").split(".")[0] or "page"
    out.append(StreamSource(link=page_url, type="hoster", quality=f"{page_host_label} (page)"))
    return out


def _is_player_iframe(url: str) -> bool:
    """Heurystyka: czy iframe wygląda na player a nie reklamę."""
    if AD_DOMAIN_RE.search(url) or AD_QUERY_RE.search(url) or DEAD_HOSTER_RE.search(url):
        return False
    # Player path, `/e/`, `/embed/`, `/video/embed/`
    if PLAYER_PATH_RE.search(url):
        return True
    # Bare slug, `<host>/<id>` (no folder, no query), sdefx.cloud-style.
    parsed = urlparse(url if url.startswith("http") else "https:" + url.lstrip("/"))
    return bool(BARE_SLUG_PATH_RE.match(parsed.path)) and not parsed.query


_PREVIEW_ATTR_RE = re.compile(
    r"""\sdata-(?:trailer|preview)[\w-]*\s*=\s*(?:"[^"]*"|'[^']*')""", re.IGNORECASE
)


def _extract_direct_stream_urls(page_html: str, page_url: str) -> list[StreamSource]:
    """Stage 0.5: scan page for direct mp4/m3u8 URLs (porn4days→iceyfile/gounlimited
    download links, xmoviesforyou native player). Returns deduplicated sources
    ordered by quality desc.

    Returns empty list jeśli żadnych nie znaleziono lub wszystkie są na blacklisted
    hosterach (streamtape itp.).
    """
    seen: set[str] = set()
    sources: list[tuple[int, StreamSource]] = []  # (quality_int, source) for sorting

    quality_map = {
        "2160p": 2160, "1080p": 1080, "720p": 720,
        "480p": 480, "360p": 360, "240p": 240, "144p": 144,
    }

    page_host = (urlparse(page_url).hostname or "").removeprefix("www.")
    page_referer = f"https://{page_host}/" if page_host else page_url

    # Kafelki "podobne" maja zwiastuny w data-trailer/data-preview; sxyland oddawal
    # 25-sekundowy cudzy trailer (gammacdn .../tr_..._720p.mp4) jako film sceny, losowo,
    # bo kafelki zmieniaja sie przy kazdym pobraniu (zgloszenie 23269128, 2026-10-12).
    page_html = _PREVIEW_ATTR_RE.sub("", page_html)

    for m in _DIRECT_MP4_RE.finditer(page_html):
        url = m.group("url")
        if url in seen:
            continue
        seen.add(url)
        if DEAD_HOSTER_RE.search(url) or AD_DOMAIN_RE.search(url):
            continue
        # Filter pseudo-direct URLs: file hosters (rapidgator/k2s, premium auth gate)
        # i embed pages z .mp4 suffix (playmogo/dood /d/ to HTML, nie video).
        if _NOT_DIRECT_STREAM_RE.search(url):
            continue
        # KVS false-positives (report c156e4b7/8db71220, watchporn przez _embed_iframe):
        # preview_/videos_screenshots to krótkie trailery (404), a surowy get_file/ bez
        # podpisanego query-tokena daje 403, kt_player dokłada token z license_code (patrz
        # natywny watchporn.extract). Żadne z nich to pełne wideo → pomijamy.
        low = url.lower()
        if "videos_screenshots/" in low or "/preview_" in low:
            continue
        if "/trailers/" in low or "//trailers-" in low or "/trailer/" in low:
            continue
        if "/get_file/" in low and "?" not in url:
            continue
        # Quality wykrycie z nazwy pliku
        q_int = 0
        q_label = "mp4"
        for q_str, q_val in quality_map.items():
            if q_str in low:
                q_int = q_val
                q_label = q_str
                break
        sources.append((q_int, StreamSource(link=url, type="mp4", quality=q_label, referer=page_referer)))

    for m in _DIRECT_M3U8_RE.finditer(page_html):
        url = m.group("url")
        if url in seen:
            continue
        seen.add(url)
        if DEAD_HOSTER_RE.search(url) or AD_DOMAIN_RE.search(url):
            continue
        if _NOT_DIRECT_STREAM_RE.search(url):
            continue
        # m3u8 traktujemy jako wyższą jakość (adaptive)
        sources.append((10000, StreamSource(link=url, type="m3u8", quality="auto", referer=page_referer)))

    sources.sort(key=lambda x: -x[0])
    return [s for _, s in sources]


def extract(
    page_url: str,
    *,
    timeout: float = 60.0,
    page_html: str | None = None,
) -> list[StreamSource] | None:
    # `page_html` podaje ekstraktor, ktory musial pobrac strone po swojemu (porndish:
    # obejscie zepsutego cache serwisu i kontrola, czy to wlasciwy wpis).
    deadline = time.monotonic() + min(timeout, _BUDGET_SEC)
    if page_html is None:
        page_html = fetch_tube_html(page_url, timeout=min(timeout, _BUDGET_SEC))

    # Stage 0.5: direct .mp4/.m3u8 URLs on page (porn4days→iceyfile, niektóre xmoviesforyou
    # native players). Wymagamy quality marker w path (`<N>p.mp4`) żeby uniknąć
    # thumbnail-preview false-positives. Jeśli znaleziono → zwracamy, skipping iframe
    # processing, direct stream URL > WebView fallback.
    direct_sources = _extract_direct_stream_urls(page_html, page_url)
    if direct_sources:
        log.info("embed_iframe: found %d direct stream URLs on %s",
                 len(direct_sources), page_url)
        return direct_sources

    # Znajdź WSZYSTKIE iframe-y które wyglądają na player. Wcześniej braliśmy tylko
    # pierwszy, ale niektóre tubes (siskavideo) mają kilku hosterów na stronie,
    # gdy pierwszy ma CF challenge / ad-heavy player (playmogo), drugi (luluvid)
    # może być cleaner. Dedupe po URL żeby nie dublować tego samego playera.
    # Trzymamy też raw_iframes (pre-filter) żeby odróżnić "page nie ma iframe-a" od
    # "page miał iframe ale został zablacklistowany jako malware/dead".
    kau_urls = _kau_player_urls(page_html, page_url, deadline)
    if kau_urls is None:
        kau_urls = _stream_cfg_player_urls(page_html, page_url, deadline)
    if kau_urls == []:
        raise HosterDead(f"{page_url}: API odtwarzaczy bez adresow, wpis bez filmu")

    raw_iframes_count = 0
    ad_players = 0
    iframe_urls: list[str] = []
    seen: set[str] = set()
    # Skad bierzemy kandydatow na player (kolejnosc = priorytet DOM):
    # - zwykle <iframe>;
    # - zapasowe serwery w JS (`const SERVER2_URL = "..."`, porn4days): gdy SERVER1 to
    #   martwy/zablokowany hoster, bez nich ginal caly scrape;
    # - linki <a href> do hostera (xmoviesforyou): strona nie ma iframe playera, tylko
    #   przyciski, bez tego zostawala tylko strona w WebView;
    # - `data-embed` (mypornerleak do 11.2026): iframe wstawia JS po kliknieciu, od 19.11
    #   zamiast niego adresy z API odtwarzaczy (`_kau_player_urls`), w tym samym miejscu;
    # - src iframe w stringu JS z `\/` (porndish), odkodowujemy.
    for regex, escaped in (
        (ANY_IFRAME_RE, False),
        (_JS_SERVER_URL_RE, False),
        (_ANCHOR_HOSTER_RE, False),
        (_DATA_EMBED_RE, False),
        (_JS_ESCAPED_IFRAME_SRC_RE, True),
    ):
        found = [m.group("url") for m in regex.finditer(page_html)]
        if regex is _DATA_EMBED_RE:
            found += kau_urls or []
        for candidate in found:
            candidate = candidate.strip()
            if escaped:
                candidate = candidate.replace("\\/", "/").replace('\\"', '"')
            candidate = _MIXDROP_FILE_RE.sub(r"\1/e/", candidate)
            candidate = _MIXDROP_DEAD_HOST_RE.sub(r"\1mixdrop.ag/", candidate)
            if _AD_AS_PLAYER_RE.search(candidate):
                ad_players += 1
                continue
            if AD_DOMAIN_RE.search(candidate) or AD_QUERY_RE.search(candidate):
                continue
            if regex is ANY_IFRAME_RE:
                raw_iframes_count += 1  # reklamowe iframe-y sa zawsze, nie licza sie
            if not _is_player_iframe(candidate):
                continue
            if candidate.startswith("//"):
                candidate = "https:" + candidate
            elif not candidate.startswith("http"):
                candidate = "https://" + candidate
            # Martwe domeny lulu (bez DNS) na zywa, ten sam plik (app/extractors/lulu.py).
            candidate = live_lulu_url(candidate)
            if candidate not in seen:
                seen.add(candidate)
                iframe_urls.append(candidate)

    # Stable-sort: CAPTCHA-walled hosty (DoodStream variants) NA KONIEC. Zachowujemy
    # DOM order wśród non-CAPTCHA, preferred player tube'a (zazwyczaj pierwszy) zostaje.
    # Powód: siska/xmoviesforyou wstawiają playmogo (dood) jako pierwszy iframe, luluvid
    # jako drugi, bez sortu mobile bierze playmogo → CAPTCHA → czarny ekran. Z sortem
    # luluvid (lub inny clean hoster) ląduje na pozycji 1, ExoPlayer ma szansę.
    iframe_urls.sort(key=_hoster_priority)

    if not iframe_urls:
        # Wszystkie iframe-y na stronie zostały odsiane (DEAD_HOSTER_RE, np. streamtape,
        # xtapes.porn). Page-as-hoster nie pomoże bo WebView na aggregator page i tak
        # załaduje ten sam (zablacklistowany) hoster. Lepiej zwrócić None żeby mobile
        # dostał 501 i pokazał error, user wybierze inną źródło, nie dostanie malware.
        if ad_players:
            raise HosterDead(f"{page_url}: w miejscu odtwarzacza reklama, wpis bez filmu")
        if raw_iframes_count > 0:
            log.info(
                "embed_iframe: %d iframes in %s but all blacklisted (malware/dead) — None",
                raw_iframes_count, page_url,
            )
            return None
        tabs = [m.group("url") for m in _PLAYER_TAB_RE.finditer(page_html)]
        if tabs and not any(t.strip() for t in tabs):
            raise HosterDead(f"{page_url}: przyciski odtwarzaczy bez adresow, wpis bez filmu")
        # Brak iframe-ów w ogóle (JS-only render np. mypornerleak's muliframe.js,
        # CloudFlare JS challenge na xxxfree.watch, login-walled tubes). Page-as-hoster
        # ma sens, WebView przejdzie CF challenge, wyrenderuje JS, da user'owi player.
        log.info("embed_iframe: no iframes in %s — page-as-hoster fallback", page_url)
        return _hoster_fallbacks([], page_url, skip=set())

    host = urlparse(page_url).hostname or ""
    referer = f"https://{host}/" if host else page_url

    # Stage 0: yt-dlp generic na PAGE URL (nie iframe). Niektóre tube'y (pornditt,
    # latestleaks) mają KVS player config (`kt_player(`, `license_code:`) wprost na
    # scene page'u, embed iframe to czysta CSS shell. yt-dlp generic potrafi
    # zdeszyfrować KVS URL z page'a, więc wolimy to niż WebView fallback.
    # Referer = pełny page URL (nie host root), KVS get_file/ URL jest signed
    # względem konkretnej page'a, host root daje 410.
    if all(marker in page_html for marker in ("kt_player(", "license_code")):
        from app.extractors.hoster import _try_ytdlp_hoster
        remaining = deadline - time.monotonic()
        ytdlp_url = (
            _try_ytdlp_hoster(page_url, timeout=min(_CANDIDATE_TIMEOUT, remaining))
            if remaining >= _MIN_CANDIDATE_SEC else None
        )
        # Ta sama bramka co w Stage 1, plus get_file: jego token jest z sesji yt-dlp na
        # VPS, telefon dostalby 410, a calosc szlaby przez proxy (przeglad kodu 2.11.2026).
        if ytdlp_url and _bound_to_server(ytdlp_url):
            log.info("embed_iframe: yt-dlp dal adres zwiazany z serwerem %s, ramki dla telefonu",
                     ytdlp_url[:80])
        elif ytdlp_url:
            type_hint = "m3u8" if ".m3u8" in ytdlp_url.lower() else "mp4"
            return [StreamSource(link=ytdlp_url, type=type_hint, referer=page_url)] + (
                _hoster_fallbacks(iframe_urls, page_url, skip=set())
            )

    # Stage 1: spróbuj wyekstraktować direct video URL z każdego iframe'a po kolei.
    # Direct mp4/m3u8 idzie PIERWSZY w wyniku (ExoPlayer natywnie >> WebView), ale
    # NIE pomijamy reszty iframe, dodajemy je jako hoster fallback. Powód: niektóre
    # CDN-y file storage (vidnest.live, iceyfile) blokują Hetzner ASN, Stage 1 wyciąga
    # URL z embed page, ale ani VPS proxy ani mobile go nie pobierze (No route to host
    # albo 403). Bez iframe fallbacku mobile dostaje 503 i utyka. Z fallbackiem chain:
    # direct → proxy → iframe1 (WebView) → iframe2 (WebView) → page (WebView).
    # Ramki, o ktorych hoster mowi wprost "plik usuniety" w sposob pewny (zastepczy film nowplay,
    # "File is no longer available"). Ogolnego HosterDead tu nie liczymy: strony DoodStream maja
    # ukryty blok "not found" w kazdym HTML-u.
    dead_iframes: set[str] = set()
    for idx, iframe_url in enumerate(iframe_urls):
        remaining = deadline - time.monotonic()
        if remaining < _MIN_CANDIDATE_SEC:
            log.info("embed_iframe: koniec budzetu po %d z %d ramek na %s, reszta dla telefonu",
                     idx, len(iframe_urls), page_url)
            break
        try:
            # Polowa reszty: pobranie ramki i yt-dlp na koncu maja kazde swoj timeout.
            stream_url = extract_stream_from_hoster(
                iframe_url, referer=referer, timeout=min(_CANDIDATE_TIMEOUT, remaining / 2),
            )
        except HosterDead as e:
            if "nowplay." in iframe_url.lower() or "plik usuniety" in str(e):
                dead_iframes.add(iframe_url)
            log.info("embed_iframe: %s", e)
            continue
        except Exception as e:
            log.warning("embed_iframe: extract failed for %s: %s", iframe_url, e)
            continue
        if stream_url:
            # IP-bound CDN check, skip Stage 1 result, force fallback na hoster
            # (mobile WebView pobiera embed page z phone IP). Critical dla public
            # release: premilkyway/tnmr.org bind token do requester IP.
            if _IP_BOUND_CDN_RE.search(stream_url):
                log.info(
                    "embed_iframe: stream URL %s is IP-bound CDN — skip Stage 1, fall to hoster",
                    stream_url[:80],
                )
                continue
            type_hint = "m3u8" if ".m3u8" in stream_url.lower() else "mp4"
            raw_flags = None
            if direct_hls_hoster(iframe_url):
                # manifest HLS pod `.txt`, segmenty bez wiazania z IP (playmate, vplayer)
                type_hint = "m3u8"
                raw_flags = {"mobile_direct_ok": True}
            elif MIXDROP_EMBED_RE.search(iframe_url):
                # Adres jest z IP serwera, wiec gra tylko przez proxy. Apka z resolverem dostaje
                # zamiast niego sam embed (playback.py); pobranie tu zostaje, bo wykrywa usuniete.
                raw_flags = {"phone_embed": iframe_url}
            iframe_host = urlparse(iframe_url).hostname or ""
            stream_referer = f"https://{iframe_host}/" if iframe_host else iframe_url
            sources = [StreamSource(link=stream_url, type=type_hint, referer=stream_referer, raw=raw_flags)]
            # Dodaj pozostałe iframe-y (z wyłączeniem tego z którego wyciągnięto stream)
            # jako hoster fallback. WebView załaduje embed page z własną sesją/IP/cookies,
            # może pobrać video gdy VPS proxy blocked.
            return sources + _hoster_fallbacks(iframe_urls, page_url, skip=dead_iframes | {iframe_url})

    # Stage 2: wszystkie iframe-y zwróć jako hoster sources, mobile dostaje listę
    # alternatyw, użytkownik może switchować gdy pierwszy ma overlay/CF challenge.
    # Pierwszy w liście ma być najczystszy, ale bez wiedzy a priori które są ad-heavy
    # zostawiamy kolejność DOM (zwykle authoring tube wstawia preferred player jako
    # pierwszy, a drugi jako backup). Quality ustawiamy na nazwę hosta iframe'a żeby
    # PlaybackQualityModal pokazał użytkownikowi rozróżnialne opcje (np. "playmogo"
    # vs "luluvid"). Na końcu page_url jako safety-net, gdy wszystkie iframe'y są
    # martwe (np. sxyland → xtapes.porn 301→camcaps.to 403), mobile WebView otworzy
    # główną stronę aggregator tube'a, gdzie user może wybrać alternatywny player.
    if all(u in dead_iframes for u in iframe_urls):
        raise HosterDead(f"wszystkie odtwarzacze na {page_url} maja usuniety plik")
    return _hoster_fallbacks(iframe_urls, page_url, skip=dead_iframes)
