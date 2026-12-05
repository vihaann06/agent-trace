import pytest

from billing import discounts, tax
from billing.customers import statement
from billing.fmt import format_money
from billing.invoice import Invoice, credit_note
from billing.money import round_money


@pytest.mark.parametrize("amount, expected", [(0.125, 0.13), (2.675, 2.68), (1.005, 1.01), (0.994, 0.99), (7.0, 7.0)])
def test_round_half_up(amount, expected):
    assert round_money(amount) == expected


def test_tax_rounds_half_up():
    assert tax.tax_for("US-CA", 10.0) == 0.73  # 0.725


def test_invoice_total_with_halves():
    inv = Invoice("I", "c")
    inv.add_line("a", 0.335, 1)  # 0.335 -> 0.34
    inv.add_line("b", 10.0, 1)
    assert inv.subtotal() == 10.34
    assert inv.total("US-CA", code="TAKE5") == 5.73  # 5.34 + tax 0.39


@pytest.mark.parametrize("qty", [0, -2, 1.5])
def test_bad_quantities(qty):
    with pytest.raises(ValueError):
        Invoice("I", "c").add_line("x", 1.0, qty)


def test_discounts():
    assert discounts.discount_for("half", 9.0) == 4.5
    assert discounts.discount_for("TAKE5", 20.0) == 5.0
    with pytest.raises(discounts.UnknownCode):
        discounts.discount_for("nope", 1.0)


def test_credit_note_and_statement():
    a = Invoice("A1", "acme"); a.add_line("x", 4.0, 3)
    note = credit_note(a, "CN1")
    assert [line.unit_price for line in note.lines] == [-4.0] and a.lines[0].unit_price == 4.0
    assert statement([a, note], "acme", "UK") == {"customer": "acme", "invoices": ["A1", "CN1"], "balance": 0.0}


def test_format_money():
    assert format_money(0.99, "EUR") == "€0.99"
    assert format_money(-1234567.891) == "-$1,234,567.89"
    assert format_money(3, "GBP") == "£3.00"


def test_round_money_returns_float():
    assert isinstance(round_money(3), float)
