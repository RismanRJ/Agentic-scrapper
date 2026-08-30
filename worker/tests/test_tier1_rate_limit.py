from scrapers.tier1_requests import _min_interval_seconds


def test_parses_standard_format():
    assert _min_interval_seconds("1 req / 2s") == 2.0
    assert _min_interval_seconds("5 req / 1s") == 0.2


def test_unparseable_string_means_no_limit():
    assert _min_interval_seconds("as fast as possible") == 0.0


def test_zero_requests_means_no_limit():
    assert _min_interval_seconds("0 req / 5s") == 0.0
