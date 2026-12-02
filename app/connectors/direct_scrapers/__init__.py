"""Direct tube scrapers.

Kazdy scraper pobiera tube bezposrednio; rozne tuby maja osobne limity, wiec ida rownolegle.
Wszystkie zasilaja ta sama `Source(name=SCRAPER_SOURCE_NAME)` z external_id
`f"{sitetag}:{url}"`, a resolver scala idempotentnie po tym kluczu.

Dwie sciezki: ALL_DIRECT_SCRAPERS szuka po nazwisku performera (back-catalog),
ALL_BROWSE_SCRAPERS idzie po listingu najnowszych (swiezosc, patrz `_browse_base`).

Odrzucone serwisy (kod i historia w gicie, nie dodawac ponownie bez nowego powodu):
hqfap i 4k69 (Cloudflare z JS-challenge na stronach wideo, wczesniej stub zamiast plikow),
hdporn92 (strony bez playera, popundery), porn4days (tylko streamtape),
xxxfreewatch, latestleaks, shyfap, 0dayxx, pornhat, pornditt, pornhub, redtube (0-0,4%
dopasowan do kanonu), sexu (klipy 5-10 min zamiast scen).
"""
# Wspolne Source.name dla wszystkich direct-scraperow (do 2026-06-07 "pornapp").
SCRAPER_SOURCE_NAME = "tube-scraper"

from app.connectors.direct_scrapers._browse_base import BaseBrowseScraper
from app.connectors.direct_scrapers.base import BaseDirectTubeScraper
from app.connectors.direct_scrapers.eporner import EpornerScraper
from app.connectors.direct_scrapers.eporner_api import EpornerApiScraper
from app.connectors.direct_scrapers.fpoxxx import FpoxxxScraper
from app.connectors.direct_scrapers.freshporno import FreshpornoScraper
from app.connectors.direct_scrapers.fullmovies import FullmoviesScraper
from app.connectors.direct_scrapers.fullporner import FullPornerScraper
from app.connectors.direct_scrapers.fullvideosporn import FullVideosPornScraper
from app.connectors.direct_scrapers.galaxyporn import GalaxyPornScraper
from app.connectors.direct_scrapers.hdporngg import HDPornGGScraper
from app.connectors.direct_scrapers.hentaigasm import HentaiGasmScraper
from app.connectors.direct_scrapers.hentaimama import HentaiMamaScraper
from app.connectors.direct_scrapers.hentaiplay import HentaiPlayScraper
from app.connectors.direct_scrapers.hqporner import HQPornerScraper
from app.connectors.direct_scrapers.hqporner_browse import HQPornerBrowseScraper
from app.connectors.direct_scrapers.javflix import JavflixScraper
from app.connectors.direct_scrapers.kporner8 import KPorner8Scraper
from app.connectors.direct_scrapers.latestpornvideo import LatestPornVideoScraper
from app.connectors.direct_scrapers.mypornerleak import MyPornerLeakScraper
from app.connectors.direct_scrapers.mypornerleak_browse import MyPornerLeakBrowseScraper
from app.connectors.direct_scrapers.naughtymachinima import NaughtyMachinimaScraper
from app.connectors.direct_scrapers.neporn import NepornScraper
from app.connectors.direct_scrapers.perverzija import PerverzijaScraper
from app.connectors.direct_scrapers.porn00 import Porn00Scraper
from app.connectors.direct_scrapers.pornbusy import PornBusyScraper
from app.connectors.direct_scrapers.porndish import PornDishScraper
from app.connectors.direct_scrapers.porndoe import PornDoeScraper
from app.connectors.direct_scrapers.porndupe import PorndupeScraper
from app.connectors.direct_scrapers.pornmike import PornMikeScraper
from app.connectors.direct_scrapers.porntrex import PornTrexScraper
from app.connectors.direct_scrapers.porntrex_browse import PornTrexBrowseScraper
from app.connectors.direct_scrapers.pornxp import PornXPScraper
from app.connectors.direct_scrapers.rule34video import Rule34VideoScraper
from app.connectors.direct_scrapers.siska import SiskaScraper
from app.connectors.direct_scrapers.superporn import SuperpornScraper
from app.connectors.direct_scrapers.supjav import SupjavScraper
from app.connectors.direct_scrapers.sxyland import SxyLandScraper
from app.connectors.direct_scrapers.sxyprn import SxyPrnScraper
from app.connectors.direct_scrapers.tubepornclassic import TubePornClassicScraper
from app.connectors.direct_scrapers.vjav import VjavScraper
from app.connectors.direct_scrapers.watchporn import WatchPornScraper
from app.connectors.direct_scrapers.xanimeporn import XAnimePornScraper
from app.connectors.direct_scrapers.xhamster import XHamsterScraper
from app.connectors.direct_scrapers.xmoviesforyou import XMoviesForYouScraper
from app.connectors.direct_scrapers.xnxx import XnxxScraper
from app.connectors.direct_scrapers.xnxx_browse import XnxxBrowseScraper
from app.connectors.direct_scrapers.xtapes import XtapesScraper
from app.connectors.direct_scrapers.xvideos import XVideosScraper
from app.connectors.direct_scrapers.xvideos_browse import XVideosBrowseScraper
from app.connectors.direct_scrapers.yesporn import YesPornVipScraper
from app.connectors.direct_scrapers.youperv import YoupervScraper
from app.connectors.direct_scrapers.youporn import YouPornScraper
from app.connectors.direct_scrapers.youporn_browse import YouPornBrowseScraper

ALL_DIRECT_SCRAPERS: list[type[BaseDirectTubeScraper]] = [
    HQPornerScraper,
    SxyLandScraper,
    XVideosScraper,
    XnxxScraper,
    XHamsterScraper,
    YouPornScraper,
    PornTrexScraper,
    EpornerScraper,
    # KVS, wyniki wyszukiwania stabilne; glownie orphany, ale lapie popularnych performerow.
    MyPornerLeakScraper,
    SxyPrnScraper,
]

# Browse po listingu najnowszych, raz dziennie (`app/scheduler/browse_latest.py`).
# Komentarz tylko tam, gdzie zrodlo ma nieoczywista bramke albo listing.
ALL_BROWSE_SCRAPERS: list[type[BaseBrowseScraper]] = [
    # WordPress REST (/wp-json/wp/v2/posts), bo `?s=` nie dziala.
    PerverzijaScraper,
    PornDishScraper,
    WatchPornScraper,
    YoupervScraper,
    GalaxyPornScraper,
    # Paginacja strony glownej zepsuta (strony 1-3 takie same), listing z sitemapy.
    PornBusyScraper,
    # Bramka na obsade (23% katalogu bez actor[]); to klipy 5-12 min, ale studia nowe dla nas.
    PornMikeScraper,
    # Katalog zakorkowany Cloudflare, widac ~115 scen z homepage; detale przez `?link1=watch&id=`.
    KPorner8Scraper,
    # Wertykal hentai: kanonu nie ma, wiec kazda scena jest orphanem i tak ma byc.
    HentaiMamaScraper,
    XAnimePornScraper,
    HentaiGasmScraper,
    HentaiPlayScraper,
    # 3D (SFM/Blender); rule34video odrzuca klipy krotsze niz 60 s.
    NaughtyMachinimaScraper,
    Rule34VideoScraper,
    # Pelne sceny bez studia; bramka na obsade, bo bez performera scalaly sie 0/23.
    FullPornerScraper,
    # sextu.com pod nowa marka; bramka na obsade (65-75% katalogu bez performera).
    FullVideosPornScraper,
    # Browse obok wyszukiwania: wyszukiwanie daje back-catalog, browse swiezosc.
    PornTrexBrowseScraper,
    MyPornerLeakBrowseScraper,
    YouPornBrowseScraper,
    XnxxBrowseScraper,
    FreshpornoScraper,
    FpoxxxScraper,
    LatestPornVideoScraper,
    # `?s=` ignoruje zapytanie, wiec tylko listing `/page/<n>/`.
    SiskaScraper,
    # Wszystko z kafelka listy (studio, obsada, tytul, data w alt); glownie mirrory scen z kanonem.
    XMoviesForYouScraper,
    # Sceny xtapes.la (filmy osobno, app/connectors/xtapes.py): REST jak porndish, ale strona
    # kazdego wpisu przez proxy i dlugosc z HLS odtwarzacza vp (~3 s na scene).
    XtapesScraper,
    PornXPScraper,
    Porn00Scraper,
    PornDoeScraper,
    YesPornVipScraper,
    # Studio z prefiksu tytulu; sidebar `/networks/` listowal wszystkie sieci (zawsze Brazzers).
    FullmoviesScraper,
    HDPornGGScraper,
    # Publiczne JSON API (100 filmow na zapytanie), strona sceny nie ma metadanych w SSR.
    EpornerApiScraper,
    # Katalog ~13 mln, deep-crawl ograniczony (`deep_crawl._PAGE_CAP`).
    XVideosBrowseScraper,
    # Ten sam external_id co wyszukiwanie hqporner, obie sciezki trafiaja w te sama scene.
    HQPornerBrowseScraper,
    # Chodzenie po id (listing to catch-all); dlugosc i data z api.ok.ru.
    PorndupeScraper,
    # TXXX: listing z JSON API, bez pobierania kazdej sceny.
    TubePornClassicScraper,
    # JAV (origin w JAV_ORIGINS, tylko zakladka JAV); supjav przez Bright Data.
    JavflixScraper,
    VjavScraper,
    SupjavScraper,
    NepornScraper,
    # Twardy CF 403 dla VPS, ingest przez Bright Data; bez proxy ListingUnavailable.
    SuperpornScraper,
]

__all__ = [
    "BaseDirectTubeScraper",
    "BaseBrowseScraper",
    "ALL_DIRECT_SCRAPERS",
    "ALL_BROWSE_SCRAPERS",
]
