from cart import cart_total

ITEMS = [{"price": 20.0, "qty": 2}, {"price": 10.0, "qty": 4}]  # $80.00


def test_no_discount():
    assert cart_total(ITEMS) == 80.0


def test_ten_percent_discount():
    assert cart_total(ITEMS, 10) == 72.0
