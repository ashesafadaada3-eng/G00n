"""Tagi, ktore nie opisuja tresci, tylko ja reklamuja.

Skad sie biora: czesc tubow (najmocniej sxyprn) pozwala uploaderowi wpisac dowolne
hashtagi w tytul, a uploaderzy wklejaja ten sam blok do kazdego posta. Zgloszenie
778cd5be pokazalo scene z 28 tagami, gdzie w tytule u zrodla stalo dokladnie
`#Anal #BigDicks ... #France #Hotwife #artporn #french` przy amerykanskiej scenie.

Wazne rozroznienie: TEGO NIE DA SIE naprawic wykrywaniem "spamu" statystycznie, bo
blok jest inny u kazdego uploadera, a najczestszy tag na sxyprn (Hardcore) ma tylko
47% udzialu, wiec zaden prog nie oddziela spamu od prawdziwych tagow. Da sie za to
usunac slowa, ktore NIGDY nie sa opisem tresci, niezaleznie od zrodla. Tylko to
robi ta lista.

Kryterium wpisu: tag nie zawezaja wyszukiwania, bo pasuje do niemal wszystkiego
w katalogu ("porn", "sex", "hot"), albo opisuje sposob dystrybucji, a nie tresc
("premium", "exclusive", "leaked", "download").

Znaczniki jakosci (`hd`, `4k`, `720p`, `HD Videos`) tez sa na liscie, decyzja z 2026-08-14.
Powod: apka ma osobny filtr jakosci liczony ze ZRODEL ODTWARZANIA, ktory jest wiarygodny,
a tag jest deklaracja tuba i bywa falszywy. Dwa rownolegle sygnaly o tym samym, z ktorych
jeden klamie, sa gorsze niz jeden. Samo `HD Videos` mialo 205 488 przypisan.

Swiadomie NIE na liscie: `onlyfans` (71 972 przypisan). To realny typ tresci, nie chwyt
marketingowy, ludzie tego szukaja.
"""
from __future__ import annotations

import re

#: Porownanie po slugu (lowercase, dywizy), bo ta sama rzecz przychodzi jako
#: "Full HD", "full-hd" i "FullHD".
JUNK_TAG_SLUGS: frozenset[str] = frozenset(
    {
        # pasuje do calego katalogu, wiec nie zawezaja niczego
        "porn",
        "porno",
        "sex",
        "xxx",
        "adult",
        "nude",
        "nudes",
        "hot",
        "sexy",
        "video",
        "videos",
        "movie",
        "clip",
        # marketing i sposob dystrybucji, nie tresc
        "new",
        "newest",
        "latest",
        "top",
        "best",
        "popular",
        "trending",
        "premium",
        "exclusive",
        "free",
        "leaked",
        "siterip",
        "megapack",
        "highquality",
        "high-quality",
        "watch",
        "watch-online",
        "download",
        "stream",
        "streaming",
        "online",
        "full-video",
        # znaczniki jakosci, patrz docstring: dubluja filtr liczony ze zrodel i klamia
        "hd",
        "hd-porn",
        "hd-videos",
        "sd",
        "fhd",
        "uhd",
        "full-hd",
        "fullhd",
        "ultra-hd",
        "high-definition",
        "hi-res",
        "4k",
        "8k",
        "4k-porn",
    }
)

#: Rozdzielczosc jako tag: 240p, 480p, 720p, 1080p, 2160p... Wzorzec zamiast wyliczanki,
#: bo tuby wymyslaja kolejne warianty przy kazdym re-scrape.
_RESOLUTION_RE = re.compile(r"^\d{3,4}p$")


def is_junk_tag(slug: str) -> bool:
    """True dla tagu, ktorego nie chcemy trzymac w katalogu."""
    s = slug.strip().lower()
    return s in JUNK_TAG_SLUGS or bool(_RESOLUTION_RE.match(s))
