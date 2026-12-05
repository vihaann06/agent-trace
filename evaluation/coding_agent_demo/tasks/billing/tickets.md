## BILL-201 Round half up
`money.round_money` uses `round()`, which rounds halves to even and is thrown off by binary floats
(`round(2.675, 2)` is 2.67). Amounts must round half up: 0.125 -> 0.13, 2.675 -> 2.68, 1.005 -> 1.01.
Use `Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)` and return a float.

Tests: `tests/test_money.py`. Tests for later tickets fail until those tickets are done.

## BILL-202 Line totals
`Line.total()` returns `round_money(unit_price * quantity)`. `Invoice.subtotal()` returns the sum of
the line totals, passed through `round_money`. `Invoice.add_line` raises `ValueError` unless quantity
is a positive int.

Tests: `tests/test_invoice.py::test_line_totals_and_subtotal` and `tests/test_invoice.py::test_bad_quantity`. Tests for later tickets fail until those tickets are done.

## BILL-203 Discount codes
`discounts.discount_for(code, subtotal)` returns the discount for a code in `discounts.CODES`, as an
amount rounded with `round_money`: percent codes take that percent of the subtotal, fixed codes take
a fixed amount. A discount is never more than the subtotal. Codes are case-insensitive. An unknown
code raises `discounts.UnknownCode` (a new subclass of `ValueError`).

Tests: `tests/test_discounts_tax.py::test_discounts`. Tests for later tickets fail until those tickets are done.

## BILL-204 Tax
`tax.tax_for(region, amount)` returns `round_money(amount * RATES[region])`. An unknown region raises
`ValueError`.

Tests: `tests/test_discounts_tax.py::test_tax`. Tests for later tickets fail until those tickets are done.

## BILL-205 Invoice total
`Invoice.total(region, code=None)`: the subtotal minus the discount for `code` (if any), plus the tax
for `region` on that discounted amount, passed through `round_money`.

Tests: `tests/test_invoice.py::test_total`. Tests for later tickets fail until those tickets are done.

## BILL-206 Credit notes
`invoice.credit_note(original, number)` returns a new `Invoice` with the given number, the same
customer, and a copy of each line of the original with its unit price negated (so its total is
negative).

Tests: `tests/test_invoice.py::test_credit_note`. Tests for later tickets fail until those tickets are done.

## BILL-207 Customer statements
`customers.statement(invoices, customer, region)` returns a dict: `{"customer": customer, "invoices":
[numbers of that customer's invoices, in the given order], "balance": round_money(sum of their totals
for region)}`. Credit notes count like any other invoice.

Tests: `tests/test_statements_fmt.py::test_statement`. Tests for later tickets fail until those tickets are done.

## BILL-208 Formatting
`fmt.format_money(amount, currency="USD")` formats an amount with its symbol and thousands separators:
`$1,234.50`, `£3.00`, `€0.99`; negative amounts as `-$5.00`. A currency without a symbol in
`fmt.SYMBOLS` is written after the number: `1,234.50 CHF`.

Tests: `tests/test_statements_fmt.py::test_format_money`. Tests for later tickets fail until those tickets are done.
