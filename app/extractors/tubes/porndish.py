"""porndish.com: strona sceny z obejsciem zepsutego cache serwisu, potem embed-iframe.

Zgloszenie 88085cda (2026-10-12, "nic z porndish nie dziala"): cache strony porndish
(`x-cache-handler: autoptimize-pro-cache`, `cf-cache-status: HIT`) oddaje dla kazdego
`/porn/<slug>/` CUDZY wpis. Nowsze adresy dostawaly "[DadCrush] Carly Kiss", starsze
"[MyLifeInMiami] ...", wiec kazda z ~40 tys. scen porndish grala jeden z dwoch tych samych
filmow. Telemetria liczyla to jako sukces (wideo ruszalo, tylko nie to).

Dowolny parametr w zapytaniu omija cache (`BYPASS`), wiec dokladamy `?nc=<godzina>`
(jeden wariant na godzine, zeby nie mnozyc wpisow w ich cache). Do tego kontrola: kanoniczny
adres strony musi miec ten sam slug co zadany, inaczej nie oddajemy niczego (502), bo
cudzy film jest gorszy niz brak filmu.

Od 6.11.2026 najpierw zwykly adres, `nc` dopiero gdy cache odda cudzy wpis: adres z `nc`
to zawsze pudlo w ich cache i porndish renderuje go 30-40 s, wiec resolve (budzet 40 s) i
kolejka dlugosci (20 s) odpadaly. Probka 8 zwyklych adresow: wszystkie z wlasnym wpisem.
"""
from __future__ import annotations

import logging
import re
import time
from urllib.parse import urlsplit

from app.extractors._fetch import fetch_tube_html
from app.extractors._models import StreamSource, TubePageError
from app.extractors.tubes import _embed_iframe

log = logging.getLogger(__name__)

_CANONICAL_RE = re.compile(
    r"""<link[^>]+rel=["']canonical["'][^>]+href=["']([^"']+)["']"""
    r"""|<meta[^>]+property=["']og:url["'][^>]+content=["']([^"']+)["']""",
    re.IGNORECASE,
)


def _slug(url: str) -> str:
    return urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1].lower()


def cache_busted(page_url: str) -> str:
    sep = "&" if "?" in page_url else "?"
    return f"{page_url}{sep}nc={int(time.time() // 3600)}"


def is_foreign_post(html: str, page_url: str) -> bool:
    """Strona oddala cudzy wpis (kanoniczny adres ma inny slug niz zadany)."""
    want = _slug(page_url)
    m = _CANONICAL_RE.search(html)
    got = _slug(m.group(1) or m.group(2)) if m else ""
    return bool(want and got and got != want)


def fetch_post(page_url: str, *, timeout: float) -> tuple[str, str]:
    """(HTML wpisu, adres, z ktorego przyszedl). Zwykly adres, a gdy cache odda cudzy wpis,
    jeszcze raz z `nc`."""
    html = fetch_tube_html(page_url, timeout=timeout)
    if not is_foreign_post(html, page_url):
        return html, page_url
    busted = cache_busted(page_url)
    return fetch_tube_html(busted, timeout=timeout), busted


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    html, used = fetch_post(page_url, timeout=timeout)

    if is_foreign_post(html, page_url):
        log.warning("porndish: %s oddal cudzy wpis", page_url)
        raise TubePageError(502, page_url)

    # Ten sam adres dla zapasu "cala strona w WebView": gdy zwykly dal cudzy wpis, telefon
    # dostaje wariant z `nc`.
    return _embed_iframe.extract(used, timeout=timeout, page_html=html)
