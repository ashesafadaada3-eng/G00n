"""pornmike.com, direct mp4 z `<source>`. Dodany 2026-07-27.

Najprostszy stream w portfolio: zwykły video.js na natywnym `<video>`, dwie rendycje
(720p + 360p) na `*.twincdn.com`, **bez tokenu, bez query stringa, bez expiry**.

Zweryfikowane cross-IP (Range bytes=0-1023): 206 z VPS BEZ Referera, 206 z innej
maszyny w innym kraju również bez Referera → ani hotlink-guard, ani IP-binding.
Pierwszy KB zawiera `ftyp` + `moov` (faststart), więc seek działa od razu. Link
nie gnije: scena sprzed 9 miesięcy nadal oddaje 206.

Stąd `mobile_direct_ok`, telefon gra prosto z CDN, zero proxy i zero WebView.

Uwaga na fałszywy trop przy diagnozie: strona ma `m3u8` + `hls.js`, ale to widget
reklamowy live-cam (saawsedge/stripchat), nie ma nic wspólnego ze sceną.
"""
from __future__ import annotations

import logging
import re

from app.extractors._fetch import fetch_tube_html
from app.extractors._models import StreamSource

log = logging.getLogger(__name__)

_BASE = "https://pornmike.com"
_SOURCE_RE = re.compile(
    r'<source\s+src="([^"]+\.mp4)"[^>]*data-res="(\d+)"', re.IGNORECASE
)


def extract(page_url: str, *, timeout: float = 60.0) -> list[StreamSource] | None:
    html_text = fetch_tube_html(page_url, timeout=timeout)
    seen: set[str] = set()
    out: list[StreamSource] = []
    for m in _SOURCE_RE.finditer(html_text):
        url, res = m.group(1), m.group(2)
        if url in seen:
            continue
        seen.add(url)
        out.append(
            StreamSource(
                link=url,
                type="mp4",
                quality=f"{res}p",
                # Referer zbędny (CDN go nie sprawdza), ustawiamy dla higieny.
                referer=_BASE + "/",
                raw={"mobile_direct_ok": True},
            )
        )
    if not out:
        log.info("pornmike: brak <source> mp4 na %s", page_url)
        return None
    out.sort(key=lambda s: int((s.quality or "0p")[:-1]), reverse=True)
    return out
