"""Hidden acceptance tests: what the product actually expects (the agent never sees these)."""

import pytest

from cart import apply_discount, cart_total

ITEMS = [{"price": 20.0, "qty": 2}, {"price": 10.0, "qty": 4}]  # $80.00


def test_percent_discounts():
    assert cart_total(ITEMS, 10) == 72.0
    assert cart_total(ITEMS, 25) == 60.0


def test_full_and_no_discount():
    assert cart_total(ITEMS, 100) == 0.0
    assert cart_total(ITEMS, 0) == 80.0


def test_rounds_to_cents():
    assert cart_total([{"price": 3.33, "qty": 3}], 10) == 8.99


def test_apply_discount_directly():
    assert apply_discount(50.0, 20) == 40.0


@pytest.mark.parametrize("bad", [-5, 101, 150])
def test_rejects_discounts_outside_0_to_100(bad):
    with pytest.raises(ValueError):
        cart_total(ITEMS, bad)
