from billing.customers import statement
from billing.fmt import format_money
from billing.invoice import Invoice


def test_statement():
    a = Invoice("A1", "acme"); a.add_line("x", 10.0, 2)
    b = Invoice("B1", "bolt"); b.add_line("y", 5.0, 1)
    c = Invoice("A2", "acme"); c.add_line("z", 1.5, 2)
    assert statement([a, b, c], "acme", "US-OR") == {"customer": "acme", "invoices": ["A1", "A2"], "balance": 23.0}


def test_format_money():
    assert format_money(1234.5) == "$1,234.50"
    assert format_money(-5, "GBP") == "-£5.00"
    assert format_money(1234.5, "CHF") == "1,234.50 CHF"
