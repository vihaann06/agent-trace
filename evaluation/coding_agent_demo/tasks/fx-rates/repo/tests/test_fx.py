from fx import convert


def test_usd_to_gbp():
    assert convert(100, "USD", "GBP") == 79.0


def test_gbp_to_usd():
    assert convert(79, "GBP", "USD") == 100.0


def test_same_currency():
    assert convert(12.5, "CAD", "CAD") == 12.5
