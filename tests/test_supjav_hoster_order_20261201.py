"""supjav: kolejnosc hosterow i streamtape poza lista (1.12.2026, zgloszenia 1ad80517, e3f50b33).

Apka gra pierwszy hoster i po bledzie przechodzi na nastepny, wiec kolejnosc decyduje, co gra.
"""
from __future__ import annotations

from app.extractors.tubes import supjav

_PAGE = (
    "<h1>X</h1>"
    + "".join(f'<a class="btn-server" data-link="{h * 16}">S</a>' for h in "abcde")
    + "x" * 16000
)

_HOSTERS = {
    "a" * 16: "https://streamtape.com/e/Qe6XAZy1zpt0DYK/x.mp4",
    "b" * 16: "https://vvaassjjav.xyz/e/a978f7ad1c3a",
    "c" * 16: "https://fc2stream.tv/e/jqxgpgzse73s",
    "d" * 16: "https://voe.sx/e/jnuofqjt3fkw",
    "e" * 16: "https://luminscdn.xyz/e/fjr6hrd9gkr3",
}


def test_order_voe_then_packer_then_rest_without_streamtape(monkeypatch):
    monkeypatch.setattr(supjav, "provided_html", lambda _u: _PAGE)
    monkeypatch.setattr(supjav, "_resolve_hoster", lambda dl, timeout: _HOSTERS[dl])
    out = supjav.extract("https://supjav.com/1.html")
    assert [s.link for s in out] == [
        "https://voe.sx/e/jnuofqjt3fkw",
        "https://fc2stream.tv/e/jqxgpgzse73s",
        "https://luminscdn.xyz/e/fjr6hrd9gkr3",
        "https://vvaassjjav.xyz/e/a978f7ad1c3a",
    ]
    assert all(s.type == "hoster" for s in out)


def test_hoster_rank():
    assert supjav._hoster_rank("https://voe.sx/e/x") == 0
    assert supjav._hoster_rank("https://evsishere.xyz/embed/x") == 1
    assert supjav._hoster_rank("https://turbovidhls.com/t/x") == 2
