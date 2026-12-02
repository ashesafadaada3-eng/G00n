"""Stream URL extractors per-tube.

Public API:
  - `try_extract(sitetag, page_url) -> list[StreamSource] | None`
  - `StreamSource` (dataclass)
  - `HosterDead` (exception)
  - `extract_stream_from_hoster(iframe_url, *, referer)`, generic packer-based hoster extract
  - `fetch_tube_html(url)`, Chrome TLS fingerprint fetch (curl_cffi)
  - `browser_get(url)`, low-level

Kazdy tube ma modul `app.extractors.tubes.<tube>` z `extract(page_url)`; registry nizej
mapuje sitetag na extractor. Historia zmian toru (WebView, proxy, natywny) jest w gicie.
"""
from __future__ import annotations

import logging
from collections.abc import Callable

from app.extractors._fetch import browser_get, fetch_tube_html
from app.extractors._models import HosterDead, StreamSource, TubePageError
from app.extractors._page_html import NeedsPageHtml
from app.extractors.hoster import extract_stream_from_hoster, unpack_packer
from app.extractors.tubes import (
    _embed_iframe,
    _vps_blocked_fallback,
    _ytdlp,
    eporner,
    freshporno,
    fullmovies,
    fullvideosporn,
    galaxyporn,
    hdporngg,
    perverzija,
    porndish,
    fpoxxx,
    hqporner,
    fullporner,
    hentaigasm,
    hentaiplay,
    hentaimama,
    naughtymachinima,
    rule34video,
    xanimeporn,
    kporner8,
    javflix,
    neporn,
    porndupe,
    pornoflix,
    tubepornclassic,
    latestpornvideo,
    paradisehill,
    porn00,
    pornbusy,
    pornmike,
    porntrex,
    supjav,
    sxyprn,
    vjav,
    watchporn,
    xhamster,
    yespornvip,
    youperv,
)

log = logging.getLogger(__name__)


# Sitetag (z origin `tube:<sitetag>`) → extractor. Komentarz mowi tylko, czemu tor nie jest
# oczywisty; "phone-side" znaczy, ze adres wiaze sie z IP pobierajacego i resolwuje telefon.
_REGISTRY: dict[str, Callable[[str], list[StreamSource] | None]] = {
    # Embed mydaddy resolwuje telefon (adres pliku z IP pobierajacego); tu iframe jako
    # hoster. pornoflix to lustro hqporner dopinane do scen skasowanych na hqporner.
    "hqpornercom": hqporner.extract,
    "pornoflixcom": pornoflix.extract,
    "epornercom": eporner.extract,
    "sxyprncom": sxyprn.extract,
    # yt-dlp; adresy CDN sa ograniczone czasem, nie IP, wiec telefon gra wprost.
    "xvideoscom": _ytdlp.extract,
    "xnxxcom": _ytdlp.extract,
    "youporncom": _ytdlp.extract,
    "xhamstercom": xhamster.extract,
    # KVS: flashvars → get_file → podpisany adres CDN.
    "porntrexcom": porntrex.extract,
    "watchporn": watchporn.extract,
    "freshpornoorg": freshporno.extract,
    "porn00org": porn00.extract,
    "neporncom": neporn.extract,
    "yespornvip": yespornvip.extract,
    # get_file wiaze plik z IP pobierajacego: oddajemy go nierozwiazany, telefon idzie za 302.
    "fullmoviesxxx": fullmovies.extract,
    "hdporngg": hdporngg.extract,
    # acctoken z IP serwera: tylko WebView. Skasowany film = HosterDead (2026-10-15).
    "fpoxxx": fpoxxx.extract,
    # Strony z iframe hostera (playmogo/dood, luluvid): telefon resolwuje hoster.
    "sxylandcom": _embed_iframe.extract,
    "siskavideo": _embed_iframe.extract,
    "xmoviesforyoucom": _embed_iframe.extract,
    "mypornerleakcom": _embed_iframe.extract,
    # Ramki 65s.io i 38x.io (player vp, HLS direct), strona przez proxy (Cloudflare 403 dla VPS).
    "xtapes": _embed_iframe.extract,
    "latestpornvideocom": latestpornvideo.extract,
    # Wlasny ekstraktor: obejscie cache serwisu, ktory oddawal cudze wpisy (2026-10-15).
    "porndishcom": porndish.extract,
    # Zwykle mp4 bez tokenu; CDN pilnuje najwyzej Referera.
    "youpervcom": youperv.extract,
    "pornmike": pornmike.extract,
    # Rodzina seekplayer, HLS przez /proxy/hls.
    "galaxyporncom": galaxyporn.extract,
    # loadvid, seekplayer albo zpi.cx; upload18 jako embed dla telefonu (token z IP).
    "pornbusycom": pornbusy.extract,
    # JWPlayer `sources`, nie JSON-LD (zawsze 144p). Cap 720p, CDN dlawi wyzsze.
    "8kpornercom": kporner8.extract,
    "hentaimama": hentaimama.extract,
    "hentaigasm": hentaigasm.extract,
    "hentaiplay": hentaiplay.extract,
    "naughtymachinima": naughtymachinima.extract,
    # acctoken z IP pobierajacego: telefon resolwuje sam (getfileResolver).
    "rule34video": rule34video.extract,
    "xanimeporn": xanimeporn.extract,
    "fullporner": fullporner.extract,
    # TXXX: videofile.php → get_file. CDN daje VPS-owi 429, wiec health-check z VPS jest slepy.
    "fullvideosporn": fullvideosporn.extract,
    # Natywny HLS przez xtremestream. Host playera rotuje; zanim przelaczysz tor,
    # sprawdz probke stron, nie jedna (regresja 2026-08-18).
    "perverzijacom": perverzija.extract,
    # WebView (player Yii2 zwiazany z sesja).
    "paradisehillcc": paradisehill.extract,
    # WebView z IP telefonu: token z IP pobierajacego albo stream dopiero po kliknieciu.
    "pornxpph": _vps_blocked_fallback.extract,
    "porndoecom": _vps_blocked_fallback.extract,
    "superporncom": _vps_blocked_fallback.extract,
    # JAV i retro (TXXX, embed-aggregator).
    "javflix": javflix.extract,
    "vjav": vjav.extract,
    "tubepornclassic": tubepornclassic.extract,
    "supjav": supjav.extract,
    # Plik na OK.ru za skorka KVS (patrz tubes/porndupe.py).
    "porndupe": porndupe.extract,
}


def try_extract(
    sitetag: str, page_url: str, *, page_html_ok: bool = False
) -> list[StreamSource] | None:
    """Próbuje rozwiązać stream URL dla danego tube'a + page_url.

    Zwraca listę StreamSource (różne quality/kontener) lub None gdy:
      - brak extractora dla tego sitetag
      - extractor zwrócił None / nie znalazł URL'a

    Raises HosterDead gdy embed page wprost mówi że video deleted/not found,
    caller (playback.py) łapie i oznacza playback_source.dead_at.

    `page_html_ok=True` przepuszcza `NeedsPageHtml` (strone moze pobrac telefon, patrz
    _page_html.py); pozostali wolajacy dostaja jak dotad None.
    """
    extractor = _REGISTRY.get(sitetag)
    if extractor is None:
        return None
    try:
        return extractor(page_url)
    except (HosterDead, TubePageError):
        raise
    except NeedsPageHtml:
        if page_html_ok:
            raise
        log.info("extractor for %s needs the page from the phone: %s", sitetag, page_url)
        return None
    except Exception as e:
        log.warning("extractor for %s failed on %s: %s", sitetag, page_url, e)
        return None


def supported_sitetags() -> tuple[str, ...]:
    """Zwraca listę sitetag-ów które mają zarejestrowany extractor."""
    return tuple(_REGISTRY.keys())


def is_vps_blocked_fallback(sitetag: str) -> bool:
    """True gdy serwer nie ma jak rozwiazac strony (IP-bound CDN / ad-heavy / CAPTCHA, np.
    pornxpph): oddaje ja telefonowi, a ten gra przez wlasny resolver albo WebView. Lista
    scen stawia takie zrodla NIZEJ, gdy scena ma tez natywne (bug-report 2026-06-07: fpoxxx
    w WebView przed dzialajacym freshporno), a sprawdzanie martwych zrodel je pomija.

    fpoxxx ma od 2026-10-12 wlasny ekstraktor (wykrywa skasowany film), wiec tu juz nie
    wpada. Tak ma zostac: gra w 97% przez resolver na telefonie, natywnie (7 dni do 12.11)."""
    return _REGISTRY.get(sitetag) is _vps_blocked_fallback.extract


__all__ = [
    "try_extract",
    "supported_sitetags",
    "StreamSource",
    "HosterDead",
    "TubePageError",
    "extract_stream_from_hoster",
    "unpack_packer",
    "fetch_tube_html",
    "browser_get",
]
