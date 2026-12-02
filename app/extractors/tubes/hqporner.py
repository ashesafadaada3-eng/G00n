"""hqporner.com: strona → iframe hostera (mydaddy.cc, hqwo.cc, starsze flyflv.com).

Adresy mp4 w embedzie (bigcdn.cc, flyflv z `ip=` w sciezce) wiaza sie z IP, ktore pobralo
embed. Do 2026-11-02 backend pobieral embed i puszczal wideo przez nasze proxy
(force_proxy), wbrew zasadzie "bez proxy wideo". Teraz embed pobiera telefon
(mobile/src/lib/hqpornerResolver.ts), a tu oddajemy sam iframe jako hoster: gdy resolver
na telefonie zawiedzie (albo apka jest sprzed niego), otwiera go WebView z Refererem
hqporner. Stara wersja z parsowaniem `<source>`: `git show ffcb0f1:app/extractors/tubes/hqporner.py`.
"""
from __future__ import annotations

import logging
import re

from app.extractors._fetch import fetch_tube_html
from app.extractors._models import StreamSource

log = logging.getLogger(__name__)


# Iframe szukamy TYLKO w `<div id="playerWrapper">`: wokol playera stoja 2-3 iframe z
# reklamami (adtng, goaserv, mavrtracktor), a regex przez caly dokument trafial w nie.
_PLAYER_WRAPPER_RE = re.compile(
    r'<div[^>]+id=["\']?playerWrapper["\']?[^>]*>(.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
_PLAYER_IFRAME_RE = re.compile(r'<iframe[^>]+src=["\']([^"\']+)', re.IGNORECASE)

# Hosty playera; hqporner zmienia je co kilka miesiecy. Inny host = reklama, nie oddajemy go.
_VIDEO_IFRAME_HOST_RE = re.compile(
    r"//(?:[a-z0-9-]+\.)?(?:mydaddy|hqwo|hqporner|flyflv)\.[a-z]{2,4}/",
    re.IGNORECASE,
)


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    page_html = fetch_tube_html(page_url, timeout=timeout)
    wrapper_m = _PLAYER_WRAPPER_RE.search(page_html)
    if not wrapper_m:
        log.warning("hqporner: no playerWrapper div in %s", page_url)
        return None
    iframe_m = _PLAYER_IFRAME_RE.search(wrapper_m.group(1))
    if not iframe_m:
        log.warning("hqporner: no iframe inside playerWrapper for %s", page_url)
        return None
    iframe_src = iframe_m.group(1).strip()
    if iframe_src.startswith("//"):
        iframe_src = "https:" + iframe_src
    elif iframe_src.startswith("/"):
        iframe_src = f"https://hqporner.com{iframe_src}"

    if not _VIDEO_IFRAME_HOST_RE.search(iframe_src):
        log.warning("hqporner: iframe host not whitelisted (likely ad): %s", iframe_src)
        return None
    return [StreamSource(link=iframe_src, type="hoster")]
