"""supjav.com, JAV embed-aggregator. Resolve data-link → hoster (phone-side).

supjav chowa realny hoster za `data-link` (hex) na przyciskach serwerów (TV/FST/ST/VOE).
base.js: klik serwera → iframe `src = lk1.supremejav.com/supjav.php?l=<data-link>&bg=`.
supjav.php robi `OLID = data-link.reverse()` (odwrócenie stringa hex) i ładuje
`supjav.php?c=<OLID>`, które 302-uje na realny hoster (RE 2026-07-10):
  TV → turbovidhls.com, FST → fc2stream.tv, ST → streamtape.com, VOE → voe.sx

Flow ekstraktora (on-demand, play time):
  1. fetch detail `/<id>.html` PRZEZ proxy (Bright Data, supjav CF-blokuje VPS IP),
  2. parse `data-link` z `.btn-server`,
  3. reverse hex → GET `lk1.supremejav.com/supjav.php?c=<rev>` (direct z VPS, follow 302)
     → finalny hoster URL,
  4. zwróć type='hoster' → telefon resolwuje (dood/filemoon natywnie, reszta WebView
     fallback z residential IP). lk1 osiągalny z VPS bez proxy; tylko detail wymaga proxy.
"""
from __future__ import annotations

import logging
import re
import time

import curl_cffi.requests as _rq

from app.config import get_settings
from app.extractors._fetch import _DEFAULT_IMPERSONATE, browser_get
from app.extractors._models import StreamSource
from app.extractors._page_html import NeedsPageHtml, phone_can_fetch, provided_html

log = logging.getLogger(__name__)

_LK = "https://lk1.supremejav.com/supjav.php"
_DATA_LINK_RE = re.compile(r'class="btn-server[^"]*"\s+data-link="([0-9a-f]{16,})"', re.IGNORECASE)
# reklama/tracker domeny które lk1 czasem zwraca zamiast hostera, odrzucamy.
_AD_RE = re.compile(r"(snaptrckr|trackwilltrk|mayzaent|eix304|doppiocdn|/ad\?)", re.IGNORECASE)

# Budzet jednego resolve (przeglad kodu 2.11.2026): 20 prob przez proxy po 60 s i 40 s na
# kazdy data-link potrafily trzymac watek API kilkanascie minut. Zdrowa proba przez proxy
# to ok. 0,5 s, a lk1 odpowiada w sekunde, wiec krotkie timeouty niczego nie tna.
_DEADLINE_SEC = 35.0
_PAGE_TRY_TIMEOUT = 10.0
_LK_TIMEOUT = 8.0


def fetch_supjav_html(
    url: str, *, proxy: str | None, timeout: float, tries: int = 20, deadline: float | None = None
) -> str:
    """Fetch supjav przez proxy z retry. Bright Data rotuje IP per-request, a CF
    przepuszcza tylko część IP (reszta dostaje ~6KB challenge). Retry aż trafimy IP
    który przechodzi (realna strona ma `data-link=`/`<h1>` i jest duża). Zwraca '' gdy
    wszystkie próby padły.

    2026-10-18 (zgloszenie aae12807): przepuszcza ok. 23% IP (bylo ok. 40%), proba z
    wyzwaniem trwa ok. 0,5 s. Przy 6 probach 35% odtworzen konczylo sie "extractor
    returned nothing"; 20 prob to ponad 99% i najwyzej ok. 10 s.

    `deadline` (time.monotonic) konczy proby wczesniej; kazda dostaje najwyzej to, co
    zostalo do niego."""
    last = ""
    for _ in range(max(1, tries)):
        try_timeout = timeout
        if deadline is not None:
            try_timeout = min(timeout, deadline - time.monotonic())
            if try_timeout < 1.0:
                break
        try:
            res = browser_get(url, timeout=try_timeout, proxy=proxy)
            html = res.text
        except Exception:
            html = ""
        last = html or last
        if _is_real_page(html):
            return html
    return last


def _resolve_hoster(data_link: str, timeout: float) -> str | None:
    """reverse hex → lk1 supjav.php?c= → follow 302 → finalny hoster URL."""
    olid = data_link[::-1]
    try:
        s = _rq.Session(impersonate=_DEFAULT_IMPERSONATE)
        # stream: potrzebny tylko adres po przekierowaniach, nie strona hostera.
        r = s.get(
            f"{_LK}?c={olid}",
            headers={"Referer": "https://lk1.supremejav.com/"},
            allow_redirects=True,
            timeout=timeout,
            stream=True,
        )
        final = str(r.url)
        r.close()
    except Exception as e:
        log.info("supjav: lk1 resolve failed (%s): %s", data_link[:12], e)
        return None
    # supjav.php bez realnego hostera zostaje na lk1 (albo leci na ad) → odrzuć.
    if "supremejav.com" in final or _AD_RE.search(final):
        return None
    # lk1 dokleja fragment `#supjav.com@<code>` (metadata), hostery go ignorują, tniemy.
    return final.split("#", 1)[0]


def _is_real_page(html: str) -> bool:
    return bool(html) and len(html) > 15000 and ("data-link=" in html or "<h1>" in html)


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    deadline = time.monotonic() + min(timeout, _DEADLINE_SEC)
    html = provided_html(page_url)
    if html is None:
        proxy = get_settings().brightdata_proxy_url
        if not proxy:
            log.info("supjav: brak proxy, strone %s pobierze telefon", page_url)
            raise NeedsPageHtml(page_url)
        # Mniej prob, gdy telefon moze pobrac strone sam: przechodzi Cloudflare od razu,
        # a kazda proba z wyzwaniem to ok. 0,5 s czekania na ekranie.
        tries = 6 if phone_can_fetch() else 20
        # Strona musi zostawic czas na co najmniej jedno zapytanie do lk1.
        html = fetch_supjav_html(
            page_url, proxy=proxy, timeout=min(timeout, _PAGE_TRY_TIMEOUT), tries=tries,
            deadline=deadline - _LK_TIMEOUT,
        )
        if not _is_real_page(html):
            log.info("supjav: detail fetch failed (CF) %s, prosze telefon", page_url)
            raise NeedsPageHtml(page_url)

    data_links = list(dict.fromkeys(_DATA_LINK_RE.findall(html)))
    if not data_links:
        log.info("supjav: brak data-link na %s", page_url)
        return None

    seen: set[str] = set()
    out: list[StreamSource] = []
    for dl in data_links:
        remaining = deadline - time.monotonic()
        if remaining < 1.0:
            log.info("supjav: koniec budzetu, %d z %d serwerow na %s", len(out), len(data_links), page_url)
            break
        hoster = _resolve_hoster(dl, timeout=min(timeout, _LK_TIMEOUT, remaining))
        if not hoster or hoster in seen or "streamtape." in hoster.lower():
            continue
        seen.add(hoster)
        host = hoster.split("/")[2] if "://" in hoster else hoster
        # Label serwera bez cyfr (host "fc2stream.tv" psułby _quality_to_int → "2" jako
        # jakość → zły `best`). Zostawiamy skróconą, bezcyfrową nazwę do pickera.
        label = re.sub(r"\d+", "", host.split(".")[0]).upper() if host else None
        out.append(
            StreamSource(
                link=hoster,
                type="hoster",
                quality=label or None,
                referer="https://supjav.com/",
            )
        )
    if not out:
        log.info("supjav: żaden data-link nie rozwiązał się na hoster (%s)", page_url)
        return None
    out.sort(key=lambda s: _hoster_rank(s.link))
    return out


# Kolejnosc hosterow (1.12.2026). Apka gra pierwszy, a od paczki z tego dnia po bledzie sieci,
# 404 albo nieudanym resolverze przechodzi na nastepny. voe pierwszy (voeResolver.ts, ok. 2 s).
# Potem spakowany JWPlayer z m3u8, ktory telefon rozpakowuje sam (packerHoster.ts): na scenach
# z plikiem skasowanym na voe te hostery dalej graly. vvaassjjav ma wlasne API i wykrywa WebView,
# wiec na koncu. streamtape wypada: na sprawdzonych scenach "Video not found", a jego strona w
# WebView potrafila sciagac pliki (patrz dooplay.SKIP_HOSTERS).
_PACKER_HOSTS = ("fc2stream.", "evsishere.", "luminscdn.")


def _hoster_rank(link: str) -> int:
    low = link.lower()
    if "//voe." in low or ".voe." in low:
        return 0
    if any(h in low for h in _PACKER_HOSTS):
        return 1
    return 2
