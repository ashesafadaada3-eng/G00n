"""Browser-impersonation HTTP fetcher dla tube'ów blokujących Pythonowy TLS fingerprint.

Niektóre Cloudflare-fronted tube'y (np. perverzija) blokują httpx na podstawie JA3
TLS hash (charakterystycznego dla Pythonowego stacka), zwracając 403 nawet z dobrym
UA + Referer. `curl_cffi` używa libcurl + skompilowanej wersji TLS lib z prawdziwego
Chrome'a, dzięki czemu ja3 hash jest identyczny jak browser → CF wpuszcza.
"""
from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections.abc import Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass
from urllib.parse import urlparse

from curl_cffi import requests as _cf_requests

from app.extractors._models import TubePageError
from app.extractors._page_html import provided_html

log = logging.getLogger(__name__)


_DEFAULT_IMPERSONATE = "chrome120"
# Najkrotszy sensowny czas na kolejna probe fetch_tube_html.
_MIN_RETRY_SEC = 3.0
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


@dataclass
class FetchResult:
    """Mini response-like object, drop-in dla httpx.Response w naszych use case'ach."""

    status_code: int
    text: str
    url: str

    def raise_for_status(self) -> None:
        if 400 <= self.status_code < 600:
            raise TubePageError(self.status_code, self.url)


# Koniec budzetu resolve (monotonic), gdy pobranie idzie w ramach `fetch_budget`.
_deadline: contextvars.ContextVar[float | None] = contextvars.ContextVar("fetch_deadline", default=None)


@contextmanager
def fetch_budget(deadline: float) -> Iterator[None]:
    """Wszystkie pobrania w srodku dostaja najwyzej czas do `deadline` (time.monotonic()).

    Resolve w API ma 40 s (`playback._run_with_budget`), ale ekstraktory nie dostawaly tej
    liczby: `try_extract` wolal je z domyslnym 60 s, a page_get przy zapasie przez proxy
    dawal drugiej probie znowu pelny czas. Apka dostawala 503 po 40 s, a watek puli pobieral
    dalej (przeglad 2026-11-09). Teraz po budzecie kolejne pobranie od razu rzuca."""
    token = _deadline.set(deadline)
    try:
        yield
    finally:
        _deadline.reset(token)


def _capped(timeout: float) -> float:
    dl = _deadline.get()
    if dl is None:
        return timeout
    left = dl - time.monotonic()
    if left <= 0.5:
        raise TimeoutError("budzet czasu resolve wyczerpany")
    return min(timeout, left)


def browser_get(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
    follow_redirects: bool = True,
    impersonate: str = _DEFAULT_IMPERSONATE,
    proxy: str | None = None,
) -> FetchResult:
    """GET z Chrome TLS fingerprint (curl_cffi).

    `proxy` (http://user:pass@host:port), routuje request przez proxy. Używane
    tylko do ingestu HTML tubów blokujących VPS IP (np. superporn przez Bright Data
    ISP proxy). NIE dla streamów."""
    timeout = _capped(timeout)
    r = _cf_requests.get(
        url,
        headers=dict(headers or {}),
        timeout=timeout,
        impersonate=impersonate,
        allow_redirects=follow_redirects,
        proxies={"http": proxy, "https": proxy} if proxy else None,
        verify=not proxy,  # Bright Data MITM CA, curl_cffi nie ma go w bundlu
    )
    return FetchResult(status_code=r.status_code, text=r.text, url=str(r.url))


# Strona bledu albo wyzwania zamiast tresci. Sprawdzamy tylko jednoznaczne znaczniki:
# skrypt `challenge-platform/scripts/jsd` Cloudflare wkleja tez do zwyklych stron.
_CHALLENGE_MARKERS = (
    "<title>Just a moment...</title>",
    "cf_chl_opt",
    "Attention Required! | Cloudflare",
    "<title>DDoS-Guard</title>",
)


def is_challenge_page(html: str) -> bool:
    head = html[:30000]
    return any(m in head for m in _CHALLENGE_MARKERS)


# Host, ktory dal VPS-owi wyzwanie, przez ten czas idzie od razu przez proxy. Potem znowu
# jedna proba wprost, bo blokady Cloudflare na adres zwykle mijaja.
_CHALLENGED_SEC = 1800.0
_challenged_until: dict[str, float] = {}
_challenged_lock = threading.Lock()


def _html_proxy() -> str | None:
    from app.config import get_settings

    return get_settings().brightdata_proxy_url or None


def page_get(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    timeout: float = 60.0,
    follow_redirects: bool = True,
    proxy: str | None = None,
    hedge_after: float | None = None,
) -> FetchResult:
    """browser_get dla stron HTML i JSON tubow. Gdy serwis odrzuci VPS (wyzwanie Cloudflare
    albo DDoS-Guard, 403, 429), to samo zapytanie idzie jeszcze raz przez proxy ISP
    (ryczalt), a host przez `_CHALLENGED_SEC` od razu przez proxy.

    Tylko strony, nigdy wideo ani segmenty. Wczesniej kazdy serwis dostawal proxy recznie,
    dopiero po awarii: fullporner od 5.11.2026 11:00 UTC oddawal VPS-owi "Just a moment"
    i ekstraktor przez dobe nie zwrocil nic (13% udanych odtworzen), porndish to samo od
    wieczora 5.11 (GOON-BE, GOON-BD).

    `proxy` podany wprost = zawsze przez to proxy (scrapery serwisow, ktore blokuja VPS na
    stale: porndoe, vjav, xtapes).

    `hedge_after` (sekundy): gdy wprost nie odpowie w tym czasie, rownolegle rusza to samo
    zapytanie przez proxy i wygrywa pierwsza dobra odpowiedz, patrz `_hedged`."""
    host = urlparse(url).hostname or ""
    kw = {"headers": headers, "timeout": timeout, "follow_redirects": follow_redirects}
    if proxy:
        return browser_get(url, proxy=proxy, **kw)
    proxy = _html_proxy()
    if not proxy:
        return browser_get(url, **kw)
    # `timeout` to czas na obie drogi razem, druga dostaje reszte (przeglad 2026-11-09).
    end = time.monotonic() + _capped(timeout)

    def _rest() -> dict:
        return dict(kw, timeout=max(end - time.monotonic(), 1.0))

    remembered = _challenged_until.get(host, 0.0) > time.monotonic()
    if hedge_after is not None and not remembered:
        return _hedged(url, proxy, kw, hedge_after, end)
    # Kolejnosc: zapamietany host najpierw przez proxy, reszta najpierw wprost. Druga droga
    # tylko, gdy pierwsza odrzucila: porndish oddaje VPS-owi gole 403 (187 B, zapamietane w
    # ich cache), fullporner "Just a moment", a przez proxy czasem tez bywa 403.
    first, second = (proxy, None) if remembered else (None, proxy)
    try:
        res = _get_via(url, first, kw)
    except Exception as e:
        if first is None:
            raise
        log.info("%s: proxy padlo (%s), probuje wprost", host, e)
        return browser_get(url, **_rest())
    if not _rejected(res):
        return res
    if end - time.monotonic() < _MIN_RETRY_SEC:
        log.info("%s: HTTP %s, brak czasu na druga droge", host, res.status_code)
        return res
    try:
        other = _get_via(url, second, _rest())
    except Exception as e:
        log.info("%s: druga droga po HTTP %s padla: %s", host, res.status_code, e)
        return res
    if _rejected(other) or other.status_code >= 400:
        # Obie drogi odrzucone, wiec to nie blokada adresu VPS (skasowane, geo).
        return other
    if second is not None:
        _remember_challenged(host, res.status_code)
    return other


def _hedged(url: str, proxy: str, kw: dict, hedge_after: float, end: float) -> FetchResult:
    """Wprost, a po `hedge_after` s bez odpowiedzi (albo po odrzuceniu wprost) drugie zapytanie
    przez proxy, rownolegle. Wygrywa pierwsza odpowiedz bez blokady.

    Po co (GOON-DT, 1.12.2026): naughtymachinima falami po kilkanascie minut nie oddaje strony
    sceny ani bajtu przez 40 s, choc pliki statyczne z tego samego hosta ida normalnie. Jedna
    proba wprost zjadala caly budzet resolve (40 s), a zwykly zapas proxy rusza dopiero po
    odpowiedzi 403/wyzwaniu, nigdy po timeoucie. Ucinanie wprost po kilku sekundach psuloby
    z kolei strony, ktore w zly dzien rodza sie 10-30 s, wiec wprost nie jest przerywane.

    Watek, ktory przegral, konczy sie sam na swoim limicie czasu (curl nie da sie przerwac)."""
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="hedge")
    via: dict[Future, str | None] = {}

    def start(px: str | None) -> Future:
        call_kw = dict(kw, timeout=max(end - time.monotonic(), 1.0))
        # Kazdy watek z kopia kontekstu, zeby budzet resolve (`_deadline`) dzialal i tam.
        f = pool.submit(contextvars.copy_context().run, _get_via, url, px, call_kw)
        via[f] = px
        return f

    pending = {start(None)}
    bad: FetchResult | None = None
    err: Exception | None = None
    try:
        while pending:
            proxy_started = len(via) > 1
            done, pending = wait(
                pending, timeout=None if proxy_started else hedge_after, return_when=FIRST_COMPLETED
            )
            for f in done:
                try:
                    res = f.result()
                except Exception as e:
                    err = e
                    continue
                if not _rejected(res):
                    if via[f] is not None and bad is not None:
                        _remember_challenged(urlparse(url).hostname or "", bad.status_code)
                    return res
                bad = res
            if not proxy_started and end - time.monotonic() >= _MIN_RETRY_SEC:
                pending.add(start(proxy))
    finally:
        pool.shutdown(wait=False)
    if bad is not None:
        return bad
    assert err is not None
    raise err


def _remember_challenged(host: str, status: int | str) -> None:
    """Host idzie przez `_CHALLENGED_SEC` od razu przez proxy; ostrzezenie tylko przy nowym."""
    with _challenged_lock:
        fresh = _challenged_until.get(host, 0.0) <= time.monotonic()
        _challenged_until[host] = time.monotonic() + _CHALLENGED_SEC
    if fresh:
        log.warning("%s: VPS dostaje HTTP %s, strony przez proxy", host, status)


def _get_via(url: str, proxy: str | None, kw: dict) -> FetchResult:
    return browser_get(url, proxy=proxy, **kw) if proxy else browser_get(url, **kw)


def _rejected(res: FetchResult) -> bool:
    return res.status_code in (403, 429) or is_challenge_page(res.text)


def _new_session(proxy: str | None) -> _cf_requests.Session:
    if not proxy:
        return _cf_requests.Session(impersonate=_DEFAULT_IMPERSONATE)
    return _cf_requests.Session(
        impersonate=_DEFAULT_IMPERSONATE,
        proxies={"http": proxy, "https": proxy},
        verify=False,  # Bright Data MITM CA, jak w browser_get
    )


def open_page_session(url: str, *, timeout: float, label: str) -> tuple[_cf_requests.Session, int, str]:
    """Nowa sesja curl_cffi (Chrome TLS) i pobrana nia strona: (sesja, status, html).

    Sesja zostaje do kolejnych zapytan, bo tokeny get_file bywaja zwiazane z jej
    ciasteczkami. Przy bledzie sieci status 0; przy statusie >=400 html pusty.

    Zapas jak w `page_get` (przeglad 2026-11-09, wczesniej mial go tylko page_get): gdy VPS
    dostanie wyzwanie albo 403/429, strona idzie jeszcze raz w nowej sesji przez proxy ISP
    i ta sesja zostaje do dalszych zapytan. Przez proxy ida wtedy strona i przekierowania
    get_file, nigdy plik: adres CDN z KVS jest przenosny miedzy IP, a get_file hdporn.gg
    i fullmovies telefon i tak rozwiazuje sam ze strony (mobile getfileResolver.ts)."""
    host = urlparse(url).hostname or ""
    end = time.monotonic() + _capped(timeout)
    proxy = _html_proxy()
    remembered = bool(proxy) and _challenged_until.get(host, 0.0) > time.monotonic()
    order: list[str | None] = [proxy, None] if remembered else [None] + ([proxy] if proxy else [])
    first: tuple[_cf_requests.Session, int, str] | None = None
    for i, px in enumerate(order):
        left = end - time.monotonic()
        if i and left < _MIN_RETRY_SEC:
            break
        session = _new_session(px)
        try:
            resp = session.get(
                url,
                headers={"User-Agent": _DEFAULT_UA, "Accept": "text/html,application/xhtml+xml"},
                timeout=max(left, 1.0),
                allow_redirects=True,
            )
        except Exception as e:
            log.info("%s: page fetch failed %s%s: %s", label, url, " (proxy)" if px else "", e)
            if px is None:
                # Blad sieci wprost to nie blokada adresu, jak w page_get.
                return first or (session, 0, "")
            continue
        res = (session, resp.status_code, resp.text if resp.status_code < 400 else "")
        if not _rejected(resp):
            if px and i:
                _remember_challenged(host, first[1] if first else "?")
            return res
        first = first or res
    return first or (_new_session(None), 0, "")


def fetch_tube_html(
    url: str, *, timeout: float = 60.0, max_retries: int = 2, hedge_after: float | None = None
) -> str:
    """Fetch HTML strony tube'a z Chrome UA + retry dla transient failures.

    Standalone replacement dla `PornAppClient.fetch_tube_html`. Używa curl_cffi
    (browser_get) żeby ominąć JA3 fingerprint blocks na CF-fronted tube'ach.

    Retry: 5xx i empty body retry max_retries razy z exponential backoff (0.5s, 1s).
    Dla freshporno itp. które czasem zwracają 503/empty, bez retry user dostawał
    "extractor None" z transient hiccup.

    `timeout` to budzet na wszystkie proby razem, nie na kazda (przeglad kodu 2.11.2026):
    60 s razy 3 proby dawalo ok. 3 min. Kolejna proba dostaje tylko reszte budzetu i nie
    rusza, gdy po przerwie zostaloby mniej niz kilka sekund.
    """
    # Strona przyslana przez telefon (Cloudflare blokuje VPS), patrz _page_html.py.
    if (sent := provided_html(url)) is not None:
        return sent
    host = urlparse(url).hostname or ""
    headers = {
        "User-Agent": _DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9",
        "x-site": host,
    }
    deadline = time.monotonic() + timeout

    def _retry_allowed(attempt: int) -> bool:
        pause = 0.5 * (attempt + 1)
        if attempt >= max_retries or deadline - time.monotonic() - pause < _MIN_RETRY_SEC:
            return False
        time.sleep(pause)
        return True

    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        remaining = max(deadline - time.monotonic(), 1.0)
        try:
            resp = page_get(
                url, headers=headers, timeout=remaining, follow_redirects=True, hedge_after=hedge_after
            )
        except Exception as e:
            last_err = e
            log.info("fetch_tube_html attempt %d/%d for %s: %s", attempt + 1, max_retries + 1, url, e)
            if _retry_allowed(attempt):
                continue
            raise
        # Retry on 5xx (transient server error) lub puste body (CDN cache miss)
        if 500 <= resp.status_code < 600 or (resp.status_code == 200 and len(resp.text) < 500):
            if _retry_allowed(attempt):
                log.info("fetch_tube_html %s attempt %d/%d: status=%d len=%d, retry",
                         url, attempt + 1, max_retries + 1, resp.status_code, len(resp.text))
                continue
        if resp.status_code >= 400:
            raise TubePageError(resp.status_code, url)
        return resp.text
    if last_err:
        raise last_err
    raise TubePageError(0, url)


__all__ = [
    "browser_get", "page_get", "is_challenge_page", "fetch_tube_html", "open_page_session",
    "fetch_budget", "FetchResult", "_DEFAULT_UA",
]
