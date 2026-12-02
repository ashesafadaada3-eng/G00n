"""CDN wiazace token z siecia pobierajacego i budzet resolve filmow (3.11.2026).

Adres wybity na VPS daje na telefonie 403, a cale wideo szloby przez proxy, wiec taki
wynik ma isc do telefonu jako embed. Testy bez sieci.
"""
import uuid
from types import SimpleNamespace

import pytest

from app.extractors._models import HosterDead

# Ksztalt z logow proxy (morencius, 3.11.2026); z VPS asn= przychodzi puste.
_DRAMIYOS = (
    "https://wt4abc.dramiyos-cdn.com/hls2/01/08624/80lrq2yf3evv_n/master.m3u8"
    "?t=tok&s=1&e=10800&f=43120797&srv=12&i=0.0&sp=500&p1=a&p2=a&asn="
)


@pytest.mark.parametrize("url", [
    _DRAMIYOS,
    _DRAMIYOS.replace("dramiyos-cdn.com", "acek-cdn.com"),
    "https://cdn-tnmr.org/hls2/01/1/x_n/master.m3u8?t=1",
    # Kolejna domena tej rodziny, jeszcze nieznana: lapie ja sam parametr.
    _DRAMIYOS.replace("dramiyos-cdn.com", "nextcdn.example") + "64496",
])
def test_ip_bound_cdn_matches(url):
    from app.api import playback
    from app.extractors.tubes import _embed_iframe as ei
    assert ei._IP_BOUND_CDN_RE.search(url)
    assert playback._IP_BOUND_CDN_RE.search(url)


@pytest.mark.parametrize("url", [
    "https://cdn.example/hls/master.m3u8?t=1&e=2",
    "https://cdn.example/hls/master.m3u8?basn=1",
    "https://cdn.example/asn=/master.m3u8",
])
def test_time_bound_cdn_does_not_match(url):
    from app.api import playback
    from app.extractors.tubes import _embed_iframe as ei
    assert not ei._IP_BOUND_CDN_RE.search(url)
    assert not playback._IP_BOUND_CDN_RE.search(url)


def test_embed_ip_bound_stream_goes_to_phone(monkeypatch):
    from app.extractors.tubes import _embed_iframe as ei
    monkeypatch.setattr(ei, "extract_stream_from_hoster", lambda *_a, **_k: _DRAMIYOS)
    page = "<div class='iframeholder' data-embed='https://morencius.com/embed/abc123'></div>"
    out = ei.extract("https://t.example/x/", page_html=page)
    assert all(s.type == "hoster" for s in out)
    assert out[0].link == "https://morencius.com/embed/abc123"


def test_pornbusy_ip_bound_cdn_goes_to_phone(monkeypatch):
    from app.extractors.tubes import pornbusy
    page = '<meta itemprop="embedURL" content="https://morencius.com/embed/abc123">'
    monkeypatch.setattr(pornbusy, "fetch_tube_html", lambda *_a, **_k: page)
    monkeypatch.setattr(pornbusy, "extract_stream_from_hoster", lambda *_a, **_k: _DRAMIYOS)
    out = pornbusy.extract("https://pornbusy.com/x/")
    assert out[0].type == "hoster" and out[0].link == "https://morencius.com/embed/abc123"


# --- resolve filmu: timeout hostera w budzecie -------------------------------------------

class _Session:
    def __init__(self, pb):
        self.pb = pb

    def get(self, _model, _id):
        return self.pb

    def commit(self):
        pass


def _movie_pb():
    return SimpleNamespace(
        id=uuid.uuid4(), movie_id=uuid.uuid4(), origin="mangoporn:host", quality=None,
        page_url="https://movies.example/m/1/", embed_url="https://hoster.example/e/abc123",
        dead_at=None, dead_reason=None,
    )


def test_movie_hoster_timeout_fits_budget(monkeypatch):
    from fastapi import HTTPException

    from app.api import playback
    timeouts = []

    def dead_hoster(url, *, referer, timeout):
        timeouts.append(timeout)
        raise HosterDead("plik usuniety")

    monkeypatch.setattr(playback, "extract_stream_from_hoster", dead_hoster)
    pb = _movie_pb()
    with pytest.raises(HTTPException) as e:
        playback.resolve_movie_playback(pb.movie_id, pb.id, _Session(pb), device_id="d")
    assert e.value.status_code == 410

    import httpx
    monkeypatch.setattr(httpx, "get", lambda *_a, **_k: SimpleNamespace(status_code=200, text="<html>"))
    assert playback._movie_source_confirmed_dead(_movie_pb()) is True

    assert len(timeouts) == 2
    # Pobranie embedu, dedykowany ekstraktor i yt-dlp, kazde ze swoim timeoutem.
    assert all(3 * t <= playback._EXTRACT_BUDGET_SEC for t in timeouts)
