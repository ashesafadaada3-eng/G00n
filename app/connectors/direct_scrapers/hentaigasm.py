"""hentaigasm.com, browse scraper. Trzecie źródło wertykału hentai. Dodany 2026-08-04.

**Trzeci niezależny host w wertykale.** Te same odcinki co [[hentaimama]] i
[[xanimeporn]], ale znowu inne pliki: tutaj `hgasm1.com/<Tytuł Ze Spacjami>.mp4`,
tam `gdvid.info/N/...` i `download.xanimeporn.com/videos/1080p/[1080p]<id>.mp4`.
Żadna z tych trzech stron nie re-hostuje pozostałych.

Kryterium jak w całym wertykale: dla animacji nie istnieje kanon, więc każda pozycja
jest orphanem i to poprawne. Nie ma obsady ani canonical matcha.

**Wszystkie metadane bierzemy z RSS-a, nie ze strony odcinka**, i to nie jest skrót
tylko konieczność:

  - strona odcinka NIE MA daty publikacji w żadnym standardowym miejscu (ani JSON-LD,
    ani `article:published_time`, ani `<time>`), a feed ma `<pubDate>`
  - `/genre/` w HTML strony to 38 linków, czyli kolejna chmura z sidebara, a feed daje
    5 realnych kategorii: pierwsza to nazwa serii, reszta to gatunki
  - `/page/2/` nie zwraca odcinków w ogóle, a `/feed/?paged=N` stronicuje poprawnie
    i chronologicznie (strona 1 = dziś, strona 2 = tydzień wstecz)

Strona odcinka jest potrzebna wyłącznie do miniaturki, którą wyciąga z konfiguracji
JWPlayera razem z linkiem do wideo (patrz extractor `hentaigasm`).
"""
from __future__ import annotations

import re

from app.connectors.direct_scrapers._wp_feed import BaseWpFeedScraper


class HentaiGasmScraper(BaseWpFeedScraper):
    sitetag = "hentaigasm"
    base_url = "https://hentaigasm.com"
    # Miniatura z konfiguracji JWPlayera, jedyna rzecz, po ktora wchodzimy na strone.
    thumb_re = re.compile(r"image:\s*[\"']([^\"']+)[\"']")
