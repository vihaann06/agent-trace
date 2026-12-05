import pytest

from billing.invoice import Invoice, credit_note


def make():
    inv = Invoice("INV-1", "acme")
    inv.add_line("Widget", 2.5, 4)
    inv.add_line("Gadget", 12.0, 1)
    return inv


def test_line_totals_and_subtotal():
    inv = make()
    assert [line.total() for line in inv.lines] == [10.0, 12.0]
    assert inv.subtotal() == 22.0


def test_bad_quantity():
    with pytest.raises(ValueError):
        make().add_line("Bad", 1.0, 0)


def test_total():
    assert make().total("US-OR") == 22.0
    assert make().total("UK", code="SAVE10") == 23.76


def test_credit_note():
    note = credit_note(make(), "CN-1")
    assert note.number == "CN-1" and note.customer == "acme"
    assert note.total("US-OR") == -22.0
