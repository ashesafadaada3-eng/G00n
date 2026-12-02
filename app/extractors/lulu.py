"""Rodzina lulustream: martwe domeny na zywa, ten sam kod pliku.

Serwis rotuje domeny, a stare znikaja z DNS calkiem (22.11.2026: luluvdo.com, luluvid.com,
lulust.com i luluvido.com bez rekordu A, czesc bez NS). Pliki zostaja: kod z `/e/<kod>`
starej domeny otwiera ten sam film pod lplaygo.com i lulustream.com (latestpornvideo: dlugosc
1669 s co do sekundy; filmy z luluvido i luluvid 5 z 6 probek, szosty usuniety naprawde).
lplaygo.com, bo latestpornvideo osadza go od 11.2026 i apka zna go jako hoster lulu
(mobile/src/lib/packerHoster.ts), wiec telefon rozwiazuje go natywnie.

Tuby osadzaja dalej stare adresy (latestpornvideo, siska, sxyland), wiec bez podmiany telefon
dostawal "embed fetch fail: Network request failed" (latestpornvideo 52% udanych w tydzien do
22.11, wczesniej 84%).
"""
from __future__ import annotations

import re

LIVE_LULU_HOST = "lplaygo.com"
#: Domeny bez DNS. Dopisuj tylko po sprawdzeniu `dig +short @1.1.1.1 <host> A` i proby kodu
#: pod LIVE_LULU_HOST.
_DEAD_LULU_RE = re.compile(
    r"^(?P<scheme>https?:)?//(?:www\.)?(?:luluvdo|luluvid|lulust|luluvido)\.com/", re.IGNORECASE
)


def live_lulu_url(url: str) -> str:
    """Adres embedu na martwej domenie lulu podmieniony na zywa; inne adresy bez zmian."""
    if not url:
        return url
    return _DEAD_LULU_RE.sub(lambda m: f"{m.group('scheme') or 'https:'}//{LIVE_LULU_HOST}/", url)
