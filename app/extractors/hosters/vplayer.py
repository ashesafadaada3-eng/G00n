"""65s.io, 38x.io (xtapes): player "vp", Vite SPA + JW Player 8, adres HLS szyfrowany AES-CBC.

Protokol (2026-11-09, zgloszenie 84f6dc6b: "pierwsze odtwarza player strony, drugie nie
chce ruszyc wcale"; sprawdzone w Chrome DevTools z przechwyceniem crypto.subtle):
  1. Embed `https://<host>/<id>` to pusta strona (`<title>Loading</title>`) z
     `/assets/index-*.js`. `/api/stream?s=<id>&ld=1` daje tylko tytul, plakat i reklamy.
  2. Player szyfruje `<id>` i wola `GET /api/stream/tracking?c=<hex>&ld=1`. Odpowiedz to
     204 bez tresci, a w naglowku `x-tracking` siedzi zaszyfrowany JSON
     `{"stream": {"hls": ..., "tiktok": ...}, ...}`.
  3. Szyfr: AES-CBC, PKCS7, hex. Klucz to hex code pointow `keyChars` przyciety do 32
     znakow, wiec skladnik dzienny (`Date.now()/864e5`) wypada poza ciecie i klucz jest
     staly. IV to hex code pointow `saltChars` plus hex nazwy hosta, przyciete do 32.
  4. `stream.hls` to zwykly HLS z fMP4 na osobnej domenie (s2.velvetbloomart.shop,
     s2.crystalpointenterprise.site), manifest pod `.txt`, segmenty przebrane za
     `.woff`/`.woff2`. Bez wiazania z IP (VPS pobral segmenty z adresu wyliczonego z
     domowego IP), ale CDN wymaga NIEPUSTEGO Referera na kazdym zapytaniu (bez niego
     403, dowolny inny przechodzi). `stream.tiktok` trzyma segmenty jako "obrazki" na
     CDN reklam TikToka, tego nie uzywamy.

Telefon gra direct: backend oddaje Referer w `headers`, a manifest `.txt` idzie przejsciem
`/proxy/hls` (patrz playback._proxify_link), segmenty prosto z CDN.

Nieznany id: tracking 204 bez `x-tracking`, `/api/stream` mowi "Player not found, please
try again later." To nie jest pewny dowod smierci, wiec zwracamy pusto (zostaje WebView).

88z.io (241 zrodel xtapes) to tylko przekierowanie: `https://88z.io/#<hash>` woła
`/api/public/resolve?file1=<hash>` i dostaje `{"ok": true, "url": "https://38x.io/<id>"}`,
czyli ten sam player. Jawne `{"ok": false, "error": "not found"}` = plik usuniety.
"""
from __future__ import annotations

import json
import logging
import re
from urllib.parse import urljoin, urlparse

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from app.extractors._fetch import _DEFAULT_IMPERSONATE, _DEFAULT_UA
from app.extractors._models import HosterDead, StreamSource

log = logging.getLogger(__name__)

# Domeny z tym playerem w bazie (9.11.2026) i przekierowanie 88z.io na nie. 74k.io (spakowany
# JW Player, HLS na premilkyway zwiazany z IP, rozwiazuje telefon) i 44x.io to inne playery.
_HOST_RE = re.compile(r"^(?:www\.)?(?:65s|38x)\.io$", re.IGNORECASE)
_REDIRECT_HOST_RE = re.compile(r"^(?:www\.)?88z\.io$", re.IGNORECASE)
_ID_RE = re.compile(r"^/(?:e/)?([A-Za-z0-9]{3,32})/?$")
_KEY_CHARS = ("\U0001d54a", "\U0001d53c", "\U0001d56e", "\U0001d681", "\U0001d53c", "\U0001d683",
              "\U0001d4da", "\U0001d4d4", "\U0001d4e8", "\U0001d7d9", "\U0001d7da", "\U0001d7db")
_SALT_CHARS = ("\U0001f510", "\U0001f5dd", "\U0001f511", "\U0001f6aa", "\U0001f6e1", "⚡")


def _cp_hex(chars: tuple[str, ...]) -> str:
    return "".join(format(ord(c), "x") for c in chars)


_KEY = bytes.fromhex(_cp_hex(_KEY_CHARS)[:32].ljust(32, "0"))


def _iv(host: str) -> bytes:
    return bytes.fromhex((_cp_hex(_SALT_CHARS) + host.encode().hex())[:32].ljust(32, "0"))


def encrypt(text: str, host: str) -> str:
    p = padding.PKCS7(128).padder()
    data = p.update(text.encode()) + p.finalize()
    e = Cipher(algorithms.AES(_KEY), modes.CBC(_iv(host))).encryptor()
    return (e.update(data) + e.finalize()).hex()


def decrypt(hexdata: str, host: str) -> str:
    d = Cipher(algorithms.AES(_KEY), modes.CBC(_iv(host))).decryptor()
    raw = d.update(bytes.fromhex(hexdata)) + d.finalize()
    u = padding.PKCS7(128).unpadder()
    return (u.update(raw) + u.finalize()).decode()


def matches(url: str) -> bool:
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        return False
    return bool(_HOST_RE.match(host) or _REDIRECT_HOST_RE.match(host))


def _follow_redirect(url: str, *, timeout: float) -> str | None:
    """88z.io/#<hash> -> adres playera vp albo None. HosterDead przy jawnym "not found"."""
    from curl_cffi import requests as cf

    parts = urlparse(url)
    code = (parts.fragment or "").strip()
    if not code:
        return None
    try:
        r = cf.get(
            f"https://{parts.hostname}/api/public/resolve",
            params={"file1": code},
            headers={"User-Agent": _DEFAULT_UA, "Referer": f"https://{parts.hostname}/"},
            impersonate=_DEFAULT_IMPERSONATE,
            timeout=timeout,
        )
        data = r.json() or {}
    except Exception as e:
        log.info("vplayer: przekierowanie %s padlo: %s", url, e)
        return None
    if data.get("ok") is False and data.get("error") == "not found":
        raise HosterDead(f"{parts.hostname} {code}: not found")
    target = data.get("url")
    if isinstance(target, str) and _HOST_RE.match(urlparse(target).hostname or ""):
        return target
    log.info("vplayer: %s prowadzi poza rodzine vp: %s", url, target)
    return None


def _player(embed_url: str, *, timeout: float) -> tuple[str, str] | None:
    """(host, id) playera vp; 88z.io najpierw rozwiazuje na 38x.io."""
    if _REDIRECT_HOST_RE.match(urlparse(embed_url).hostname or ""):
        target = _follow_redirect(embed_url, timeout=timeout)
        if not target:
            return None
        embed_url = target
    parts = urlparse(embed_url)
    host = (parts.hostname or "").lower()
    m = _ID_RE.match(parts.path or "")
    return (host, m.group(1)) if host and m else None


def _get(url: str, *, referer: str, timeout: float, **kw):
    from curl_cffi import requests as cf

    headers = {"User-Agent": _DEFAULT_UA, "Referer": referer, **kw.pop("headers", {})}
    return cf.get(url, headers=headers, impersonate=_DEFAULT_IMPERSONATE, timeout=timeout, **kw)


def _hls_url(host: str, vid: str, *, timeout: float) -> str | None:
    """Adres HLS z zaszyfrowanego naglowka `x-tracking` (opis protokolu na gorze pliku)."""
    try:
        r = _get(
            f"https://{host}/api/stream/tracking",
            referer=f"https://{host}/{vid}",
            timeout=timeout,
            params={"c": encrypt(vid, host), "ld": "1"},
            headers={
                "Accept": "application/json, text/plain, */*",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
                "Sec-Fetch-Dest": "empty",
            },
        )
    except Exception as e:
        log.info("vplayer: tracking failed %s/%s: %s", host, vid, e)
        return None
    blob = r.headers.get("x-tracking")
    if not blob:
        log.info("vplayer: %s/%s bez x-tracking (HTTP %s)", host, vid, r.status_code)
        return None
    try:
        stream = (json.loads(decrypt(blob, host)) or {}).get("stream") or {}
    except Exception as e:
        log.warning("vplayer: nie odszyfrowano %s/%s: %s", host, vid, e)
        return None
    hls = stream.get("hls")
    return hls if isinstance(hls, str) and hls.startswith("https://") else None


def extract(embed_url: str, *, timeout: float = 20.0) -> list[StreamSource]:
    player = _player(embed_url, timeout=timeout)
    hls = _hls_url(*player, timeout=timeout) if player else None
    if not hls:
        return []
    return [
        StreamSource(
            link=hls,
            type="m3u8",
            quality=None,
            referer=f"https://{player[0]}/",
            raw={"mobile_direct_ok": True},
        )
    ]


def meta(embed_url: str, *, timeout: float = 20.0) -> dict:
    """Tytul i plakat z `/api/stream` (ingest scen xtapes). Tytul ma zwykle postac
    "Studio - Obsada - Tytul", plakat to klatka 1280x720. Pusty slownik, gdy sie nie da."""
    player = _player(embed_url, timeout=timeout)
    if not player:
        return {}
    host, vid = player
    try:
        data = _get(
            f"https://{host}/api/stream", referer=f"https://{host}/{vid}", timeout=timeout,
            params={"s": vid, "ld": "1"},
        ).json().get("data") or {}
    except Exception as e:
        log.info("vplayer: /api/stream %s/%s: %s", host, vid, e)
        return {}
    return {k: v for k in ("title", "poster") if isinstance(v := data.get(k), str) and v.strip()}


_EXTINF_RE = re.compile(r"#EXTINF:\s*([\d.]+)")


def duration_sec(embed_url: str, *, timeout: float = 20.0) -> int | None:
    """Dlugosc z listy segmentow HLS (suma #EXTINF pierwszego wariantu). xtapes nie podaje
    dlugosci sceny nigdzie; 65s i 38x tej samej sceny daly co do sekundy to samo (12.11.2026)."""
    player = _player(embed_url, timeout=timeout)
    hls = _hls_url(*player, timeout=timeout) if player else None
    if not hls:
        return None
    referer = f"https://{player[0]}/"
    try:
        text = _get(hls, referer=referer, timeout=timeout).text
        if "#EXT-X-STREAM-INF" in text:
            variant = next(
                (ln.strip() for ln in text.splitlines() if ln.strip() and not ln.startswith("#")), None
            )
            if not variant:
                return None
            text = _get(urljoin(hls, variant), referer=referer, timeout=timeout).text
    except Exception as e:
        log.info("vplayer: dlugosc %s: %s", embed_url, e)
        return None
    total = round(sum(float(x) for x in _EXTINF_RE.findall(text)))
    return total or None
