from app.resolve.movie_score import _title_signal


def test_volume_marker_before_number_is_ignored() -> None:
    score, reject, _ = _title_signal("forbidden family affairs vol 28", "forbidden family affairs 28")
    assert (score, reject) == (1.0, False)


def test_volume_marker_keeps_series_number_check() -> None:
    _, reject, reasons = _title_signal("dp fantasies vol 16", "dp fantasies 17")
    assert reject and reasons["series_number_mismatch_reject"] == [16, 17]


def test_volume_word_without_number_stays() -> None:
    score, _, reasons = _title_signal("max volume", "max")
    assert score <= 0.6 and "subset_title_cap" in reasons
