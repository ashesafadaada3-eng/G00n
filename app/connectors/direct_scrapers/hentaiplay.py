"""hentaiplay.net, browse scraper. Czwarte źródło wertykału hentai. Dodany 2026-08-04.

**Czwarty niezależny host w wertykale**: pliki leżą na `hentaiplanet.info`, podczas gdy
[[hentaimama]] ma `gdvid.info`, [[xanimeporn]] `download.xanimeporn.com`, a
[[hentaigasm]] `hgasm<N>.com`. Cztery strony, cztery osobne pule plików, żadna nie
re-hostuje pozostałych, mimo że katalogi odcinków mocno się pokrywają.

Kryterium jak w całym wertykale: dla animacji nie istnieje kanon, więc każda pozycja
jest orphanem i to poprawne. Bez obsady i bez canonical matcha.

**Metadane z RSS-a**, tak samo jak przy hentaigasm i z tego samego powodu: `/genre/`
w HTML strony to **2084 linki**, największa chmura z sidebara w całym wertykale
(dla porównania hentaigasm 38, hentaimama 118). Feed daje 6 realnych kategorii na
odcinek plus datę i tytuł. `/page/2/` nie zwraca odcinków, a `/feed/?paged=N`
stronicuje chronologicznie.

Strona odcinka jest potrzebna tylko do miniaturki; wideo wyciąga extractor `hentaiplay`.
"""
from __future__ import annotations

import re

from app.connectors.direct_scrapers._wp_feed import BaseWpFeedScraper


class HentaiPlayScraper(BaseWpFeedScraper):
    sitetag = "hentaiplay"
    base_url = "https://hentaiplay.net"
    # Miniatura jest TYLKO w JSON-LD, z escapowanymi ukosnikami. og:image na tej stronie
    # nie istnieje; pierwsza wersja scrapera dawala przez to 12/12 odcinkow bez miniatury.
    thumb_re = re.compile(r'"thumbnailUrl"\s*:\s*\[?\s*"([^"]{10,300})"')
    # „Hentai Anime", „New Hentai", rocznik: nie mowia nic o tresci odcinka.
    skip_tags = frozenset({"hentai anime", "new hentai", "english subbed", "raw"})
