import pytest

from billing import discounts, tax


def test_discounts():
    assert discounts.discount_for("SAVE10", 50.0) == 5.0
    assert discounts.discount_for("take5", 3.0) == 3.0
    with pytest.raises(discounts.UnknownCode):
        discounts.discount_for("FREE", 10.0)
    assert issubclass(discounts.UnknownCode, ValueError)


def test_tax():
    assert tax.tax_for("US-CA", 100.0) == 7.25
    assert tax.tax_for("US-NY", 200.0) == 17.75
    with pytest.raises(ValueError):
        tax.tax_for("MARS", 1.0)
