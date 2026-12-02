"""Strona tube'a pobrana przez telefon, gdy Cloudflare nie wpuszcza VPS-a.

perverzija i supjav stoja za Cloudflare, ktory odrzuca IP Hetznera. Do 2026-10-20 jedyna
droga byl Bright Data: 19.10 haslo strefy zostalo zrotowane, w `.env` zostalo stare i przez
dobe obie strony nie graly wcale. Telefon z domowym IP przechodzi wyzwanie w zwyklym
WebView (tak robi AIO Streamer, patrz reference_aio_streamer_cf_webview), wiec gdy backend
nie dostanie strony sam, mowi o tym wyjatkiem `NeedsPageHtml`. Endpoint resolve oddaje
wtedy 428 z adresem, telefon pobiera strone i przysyla jej HTML w kolejnym zapytaniu,
a ekstraktor parsuje go tak samo jak wlasny.

HTML z telefonu sluzy tylko do wyciagniecia adresow, ktore ekstraktor i tak sprawdza
regexem (host playera, data-link pod stalym lk1), i trafia wylacznie do odpowiedzi dla
tego samego zapytania, wiec podrobiona strona szkodzi tylko temu, kto ja przyslal.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_PROVIDED: ContextVar[tuple[str, str] | None] = ContextVar("provided_page_html", default=None)
# Apka zglasza naglowkiem, ze umie pobrac strone; starsze paczki OTA traktowalyby 428 jak blad.
_PHONE_OK: ContextVar[bool] = ContextVar("phone_can_fetch_page", default=False)


class NeedsPageHtml(Exception):
    """Backend nie pobral strony (Cloudflare), telefon ma ja pobrac i przyslac."""

    def __init__(self, url: str) -> None:
        super().__init__(url)
        self.url = url


@contextmanager
def use_provided_html(url: str, html: str | None, *, phone_ok: bool) -> Iterator[None]:
    """W tym bloku `provided_html(url)` oddaje HTML przyslany przez telefon, a
    `phone_can_fetch()` mowi, czy wolno go o strone poprosic."""
    token = _PROVIDED.set((url, html) if html else None)
    token_ok = _PHONE_OK.set(phone_ok)
    try:
        yield
    finally:
        _PROVIDED.reset(token)
        _PHONE_OK.reset(token_ok)


def phone_can_fetch() -> bool:
    return _PHONE_OK.get()


def provided_html(url: str) -> str | None:
    cur = _PROVIDED.get()
    if cur and cur[0] == url:
        return cur[1]
    return None
