from app.connectors.direct_scrapers.sxyprn import _card_cast


def _card(*names: str) -> str:
    links = " ".join(
        f"<a class='ps_link tdn transition' data-subkey='{n}' href='/{n.replace(' ', '-')}.html'>{n}</a>"
        for n in names
    )
    return f"<div class='post_text'>{links} in a scene</div>"


def test_card_cast_adds_linked_performers():
    assert _card_cast(_card("Lola Lux", "Angie Lynx"), "Angie Lynx") == ["Lola Lux", "Angie Lynx"]


def test_single_token_query_replaced_by_full_name():
    assert _card_cast(_card("Lola Lux", "Angie Lynx"), "Lynx") == ["Lola Lux", "Angie Lynx"]


def test_single_word_links_and_compilations_ignored():
    assert _card_cast(_card("Scott", "Dallas"), "Leo Santos") == ["Leo Santos"]
    many = _card(*(f"Name{i} Surname{i}" for i in range(8)))
    assert _card_cast(many, "Angie Lynx") == ["Angie Lynx"]
