"""Swieze rozdzialy z plakietka NEW maja date w title="18 hours ago" (29.11.2026)."""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.comics.madara import SITES, _parse_date, parse_chapter_pages, parse_comic

_NOW = datetime(2026, 11, 29, 10, 0, tzinfo=UTC)


@pytest.mark.parametrize(("text", "expected"), [
    ("18 hours ago", date(2026, 11, 28)),
    ("4 hours ago", date(2026, 11, 29)),
    ("2 days ago", date(2026, 11, 27)),
    ("a day ago", date(2026, 11, 28)),
    ("1 week ago", date(2026, 11, 22)),
    ("35 minutes ago", date(2026, 11, 29)),
    ("yesterday", date(2026, 11, 28)),
    ("March 3, 2026", date(2026, 3, 3)),
    ("", None),
    ("soon", None),
])
def test_parse_date_relative(text, expected):
    assert _parse_date(text, now=_NOW) == expected


_NEW_TAG = """
<div class="post-title"><h1>Christmas Day With Dad [Max Smeagol]</h1></div>
<ul class="main version-chap">
<li class="wp-manga-chapter    "><a href="https://novelcrow.com/comic/x/1-chapter-1/">Chapter 1</a>
<span class="chapter-release-date">
  <a href="https://novelcrow.com/comic/x/1-chapter-1/" title="4 hours ago" class="c-new-tag"><!-- --></a>
</span></li>
</ul>
"""


def test_new_tag_chapter_gets_date():
    pc = parse_comic(SITES["novelcrow"], "https://novelcrow.com/comic/x/", _NEW_TAG)
    assert pc.chapters[0].released_at is not None
    assert pc.site_updated_at is not None


def test_chapter_page_url_entities_unescaped():
    page = (
        '<div class="reading-content"><img class="wp-manga-chapter-img" '
        'data-src="https://novelcrow.com/wp-content/uploads/1%20.%20I&#039;m%20saying/006.webp"></div>'
    )
    assert parse_chapter_pages(page) == ["https://novelcrow.com/wp-content/uploads/1%20.%20I'm%20saying/006.webp"]
