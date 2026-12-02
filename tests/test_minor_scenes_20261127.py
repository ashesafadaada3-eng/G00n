"""Sceny z tagami lolicon/shotacon itp. nie wchodza i sa chowane (decyzja Jana 27.11.2026)."""
from __future__ import annotations

import pytest

from app.resolve.gates import is_minor_tag


@pytest.mark.parametrize("slug", [
    "lolicon", "loli", "shotacon", "shota", "oppai-loli", "toddlercon",
    "lolicon-hentai", "hentai-shotacon",
])
def test_minor_tags_block(slug):
    assert is_minor_tag(slug)


@pytest.mark.parametrize("slug", [
    # Pseudonim doroslej performerki, slang gejowski, tytuly o ciazy, zwykle tagi.
    "loli-pop", "bear-and-cub", "cub", "cougarand-cub", "child", "children",
    "stepmom-wants-child-eng-426jur", "petite", "teen", "", None,
])
def test_adult_tags_pass(slug):
    assert not is_minor_tag(slug)
