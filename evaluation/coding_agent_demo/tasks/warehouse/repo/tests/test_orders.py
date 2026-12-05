import pytest

from warehouse import orders


def test_order_total(inv):
    assert orders.order_total(inv, [("SAW", 1), ("BOLT", 4)]) == 24.0
    assert orders.order_total(inv, [("SAW", 1)], vat_class="zero") == 18.0


def test_unknown_vat_class(inv):
    with pytest.raises(ValueError):
        orders.order_total(inv, [("SAW", 1)], vat_class="luxury")


def test_refund(inv):
    assert orders.refund(inv, "SAW", 2) == 30.6
    assert inv.get("SAW").quantity == 2
