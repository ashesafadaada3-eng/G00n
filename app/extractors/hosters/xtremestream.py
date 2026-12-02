"""xtremestream (player perverzija): manifest HLS z segmentami AES-128 skladany po stronie backendu.

Od ok. 2026-10-12 player (`ftk_engine.js`, zaciemniony, z blokada devtools) nie gra juz
z `xs1.php`: segmenty pod starymi adresami `/cdn/down/<id>/<q>/<q><i>.html` oddaja 404,
a prawdziwe leza pod `/cdn/down/<id>/<q>_enc/<q><i>.html` i sa zaszyfrowane AES-128-CBC,
IV = numer segmentu (16 bajtow big-endian), dopelnienie PKCS7, czyli dokladnie tak jak
standardowe `#EXT-X-KEY:METHOD=AES-128` bez atrybutu IV (sprawdzone 2026-10-14: openssl
z kluczem i IV=0 daje poprawny MPEG-TS, ffprobe widzi h264 i aac).

Klucz (16 B) oddaje `proto_api.php?data=<id>&op=key&vt=<vt>` z naglowkiem `X-XS-P: 1`.
`vt` to token ze strony playera (`XSFTK.boot(id, vt, player)`), zwiazany z IP i UA
pobierajacego (ten sam vt z innego IP = 403 `forbidden-vt`), ale klucz jest jeden na film,
niezalezny od vt (sprawdzone z dwoch IP). Segmenty i stary manifest `xs1.php` (nadal
serwowany, z dobrymi dlugosciami i rotacja hostow cdn[i % n]) nie sa zwiazane z IP.

Dlatego telefon nic nie musi robic: backend sklada manifest z segmentami `_enc`, dokleja
`#EXT-X-KEY` z URI wzglednym `key.bin`, a `/proxy/hls/<token>/key.bin` oddaje klucz
pobrany na wlasny vt. Telefon ciagnie segmenty prosto z CDN (przez VPS leci ~50 kB manifestu
i 16 B klucza).

Od 2026-10-19 manifest bierzemy z `op=manifest` playera (JSON z jakosciami, dlugosciami
segmentow i lista hostow CDN), bo `xs1.php` na pervl5 i pervl6 oddaje 403, a dla jakosci,
ktorej film nie ma, pusty manifest (zgloszenie 9c2e9439). Adresy i dlugosci z JSON-a sa
identyczne z `xs1.php` tam, gdzie ten jeszcze dziala. `xs1.php` zostaje dla starego playera
(strona bez tokenu vt, ok. 1/5 katalogu), ktory ma zwykle segmenty: wtedy manifest idzie bez
klucza, tak jak dotad.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from urllib.parse import parse_qs, quote, urlparse

import httpx

log = logging.getLogger(__name__)

_UA = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Mobile Safari/537.36"
)
_PLAYER_RE = re.compile(
    r"https?://(?P<host>[a-z0-9\-]+\.xtremestream\.[a-z]+)/player/index\.php\?data=(?P<id>[0-9a-f]{16,64})",
    re.IGNORECASE,
)
_BOOT_RE = re.compile(r'XSFTK\.boot\("[0-9a-f]+",\s*"([^"]+)"')
# `https://pervl7.xspcdn01.click/cdn/down/<id>/720/7200.html` -> grupy: prefiks, jakosc, numer
_SEG_RE = re.compile(r"^(https?://[^/]+/cdn/down/[0-9a-f]+/)(\d+p?)/\2(\d+)\.html\s*$")
_DEFAULT_QUALITY = "720"
_KEY_TTL_SEC = 6 * 3600
_PLAYER_PAGE_MAX_BYTES = 64_000
_key_cache: dict[str, tuple[bytes, float]] = {}


def parse_player(player_url: str) -> tuple[str, str] | None:
    m = _PLAYER_RE.search(player_url)
    return (m.group("host"), m.group("id")) if m else None


def quality_of(player_url: str) -> str:
    q = parse_qs(urlparse(player_url).query).get("q", [_DEFAULT_QUALITY])[0]
    return q if re.fullmatch(r"\d{3,4}", q) else _DEFAULT_QUALITY


def _to_enc(line: str) -> str:
    m = _SEG_RE.match(line)
    if not m:
        return line
    return f"{m.group(1)}{m.group(2)}_enc/{m.group(2)}{m.group(3)}.html"


def _reachable(url: str, timeout: float) -> bool:
    try:
        r = httpx.get(url, headers={"User-Agent": _UA, "Range": "bytes=0-0"}, timeout=timeout)
        return r.status_code in (200, 206)
    except httpx.HTTPError:
        return False


def _player_vt(host: str, vid: str, timeout: float) -> tuple[str, str | None]:
    """(adres strony playera, token vt albo None). Stary player (strona ok. 1 MB, bez
    XSFTK.boot) tokenu nie ma, tam `xs1.php` oddaje zwykle segmenty. Strona nowego ma ok.
    3 KB, wiec czytamy tylko poczatek."""
    index_url = f"https://{host}/player/index.php?data={vid}"
    buf = b""
    with httpx.stream(
        "GET",
        index_url,
        headers={"User-Agent": _UA, "Referer": "https://tube.perverzija.com/"},
        timeout=timeout,
        follow_redirects=True,
    ) as page:
        for chunk in page.iter_bytes():
            buf += chunk
            if len(buf) > _PLAYER_PAGE_MAX_BYTES:
                break
        status = page.status_code
    m = _BOOT_RE.search(buf.decode("utf-8", "replace"))
    if not m:
        log.info("xtremestream: brak tokenu vt na %s (http %s)", index_url, status)
    return index_url, (m.group(1) if m else None)


def _manifest_data(host: str, vid: str, timeout: float) -> dict | None:
    """Odkodowana odpowiedz `op=manifest`: {"<q>": {td, n, durs, bw, res}, "cdn": [hosty]},
    XOR-owana SHA-256("M|id|vt"). None: stary player albo odpowiedz nie do odczytania."""
    try:
        index_url, vt = _player_vt(host, vid, timeout)
        if not vt:
            return None
        r = httpx.get(
            f"https://{host}/player/proto_api.php?data={vid}&op=manifest&vt={quote(vt, safe='')}",
            headers={"User-Agent": _UA, "X-XS-P": "1", "Referer": index_url},
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        log.info("xtremestream: op=manifest padlo dla %s: %s", vid, e)
        return None
    if r.status_code != 200:
        log.info("xtremestream: op=manifest dla %s http %s", vid, r.status_code)
        return None
    pad = hashlib.sha256(f"M|{vid}|{vt}".encode()).digest()
    try:
        data = json.loads(bytes(b ^ pad[i % len(pad)] for i, b in enumerate(r.content)))
    except ValueError:
        log.info("xtremestream: op=manifest dla %s nie do odczytania (%d B)", vid, len(r.content))
        return None
    return data if isinstance(data, dict) else None


def qualities(player_url: str, *, timeout: float = 15.0) -> list[str] | None:
    """Jakosci filmu, najlepsza pierwsza, z `op=manifest` nowego playera; None dla starego.

    Probka 100 scen perverzija (2026-10-19): 70x 1080/720/480, 2x 2160/1080/720/480,
    2x 720/480, 2x sama 480, 2x 540/360, 22x stary player bez vt. Sztywne 720/480 dawalo
    dla 540/360 502 "manifest producer failed" i scena nie grala wcale.
    """
    parsed = parse_player(player_url)
    data = _manifest_data(*parsed, timeout) if parsed else None
    if not data:
        return None
    qs = [k for k, v in data.items() if k.isdigit() and isinstance(v, dict) and v.get("n")]
    return sorted(qs, key=int, reverse=True) or None


def fetch_key(player_url: str, *, timeout: float = 20.0) -> bytes | None:
    """16-bajtowy klucz AES filmu, z pamiecia podreczna na 6 h (klucz nie zalezy od vt)."""
    parsed = parse_player(player_url)
    if not parsed:
        return None
    host, vid = parsed
    cached = _key_cache.get(vid)
    if cached and time.time() - cached[1] < _KEY_TTL_SEC:
        return cached[0]
    try:
        index_url, vt = _player_vt(host, vid, timeout)
        if not vt:
            return None
        # UA musi byc ten sam co przy stronie playera, vt jest pod niego liczony.
        k = httpx.get(
            f"https://{host}/player/proto_api.php?data={vid}&op=key&vt={quote(vt, safe='')}",
            headers={"User-Agent": _UA, "X-XS-P": "1", "Referer": index_url},
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        log.info("xtremestream: pobranie klucza padlo dla %s: %s", vid, e)
        return None
    if k.status_code != 200 or len(k.content) != 16:
        log.info("xtremestream: klucz dla %s http %s, %d B", vid, k.status_code, len(k.content))
        return None
    _key_cache[vid] = (k.content, time.time())
    return k.content


def build_manifest(player_url: str, *, key_uri: str = "key.bin", timeout: float = 20.0) -> str | None:
    """Manifest HLS do odegrania przez telefon: segmenty `_enc` z CDN i klucz pod `key_uri`
    (wzgledny wobec adresu manifestu). Najpierw z `op=manifest`, potem z `xs1.php`. None, gdy
    zaden wariant segmentow (zaszyfrowany ani zwykly) nie odpowiada."""
    parsed = parse_player(player_url)
    if not parsed:
        return None
    host, vid = parsed
    q = quality_of(player_url)
    data = _manifest_data(host, vid, timeout)
    if data and isinstance(data.get(q), dict):
        manifest = _manifest_from_data(vid, q, data, key_uri=key_uri, timeout=timeout)
        if manifest:
            return manifest
    return _manifest_from_xs1(host, vid, q, key_uri=key_uri, timeout=timeout)


def _manifest_from_data(vid: str, q: str, data: dict, *, key_uri: str, timeout: float) -> str | None:
    """Segment i lezy na `cdn[i % len(cdn)]` pod `/cdn/down/<id>/<q>_enc/<q><i>.html`
    (ta sama rotacja co w `xs1.php`, sprawdzone na 145 segmentach)."""
    info, cdn = data[q], data.get("cdn") or []
    durs = info.get("durs") or []
    if not cdn or not durs:
        return None
    segments = [f"https://{cdn[i % len(cdn)]}/cdn/down/{vid}/{q}_enc/{q}{i}.html" for i in range(len(durs))]
    if not _reachable(segments[0], timeout):
        log.info("xtremestream: segment %s nie odpowiada", segments[0])
        return None
    target = max(int(info.get("td") or 0), round(max(durs)))
    out = [
        "#EXTM3U",
        "#EXT-X-VERSION:3",
        f"#EXT-X-TARGETDURATION:{target}",
        "#EXT-X-MEDIA-SEQUENCE:0",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        f'#EXT-X-KEY:METHOD=AES-128,URI="{key_uri}"',
    ]
    for d, s in zip(durs, segments):
        out += [f"#EXTINF:{d},", s]
    out.append("#EXT-X-ENDLIST")
    return "\n".join(out) + "\n"


def _manifest_from_xs1(host: str, vid: str, q: str, *, key_uri: str, timeout: float) -> str | None:
    """Stary manifest: zwykle segmenty (stary player) albo przepisane na `_enc`."""
    index_url = f"https://{host}/player/index.php?data={vid}"
    try:
        m = httpx.get(
            f"https://{host}/player/xs1.php?data={vid}&q={q}",
            headers={"User-Agent": _UA, "Referer": index_url},
            timeout=timeout,
        )
    except httpx.HTTPError as e:
        log.info("xtremestream: xs1.php padlo dla %s: %s", vid, e)
        return None
    text = m.text
    if m.status_code != 200 or not text.lstrip("﻿ \t\r\n").startswith("#EXTM3U"):
        log.info("xtremestream: xs1.php dla %s http %s, nie-manifest (%d B)", vid, m.status_code, len(m.content))
        return None
    lines = text.splitlines()
    segments = [l for l in lines if l.startswith("http")]
    if not segments:
        return None
    first_enc = _to_enc(segments[0])
    if first_enc == segments[0] or not _reachable(first_enc, timeout):
        # Starszy storage: zwykle segmenty, manifest bez zmian. Jesli i te nie odpowiadaja,
        # film jest martwy po stronie hostera.
        return text if _reachable(segments[0], timeout) else None
    out: list[str] = []
    key_done = False
    for line in lines:
        out.append(_to_enc(line) if line.startswith("http") else line)
        if not key_done and line.startswith("#EXT-X-MEDIA-SEQUENCE"):
            out.append(f'#EXT-X-KEY:METHOD=AES-128,URI="{key_uri}"')
            key_done = True
    if not key_done:
        out.insert(1, f'#EXT-X-KEY:METHOD=AES-128,URI="{key_uri}"')
    return "\n".join(out) + "\n"
