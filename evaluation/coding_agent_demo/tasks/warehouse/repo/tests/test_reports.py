from warehouse import reports


def test_low_stock(inv):
    inv.receive("BOLT", 100)
    inv.receive("NUT", 2)
    assert reports.low_stock(inv) == ["NUT", "SAW"]


def test_stock_value(inv):
    inv.receive("BOLT", 10)
    inv.receive("SAW", 1)
    assert reports.stock_value(inv) == 23.0
