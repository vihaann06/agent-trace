# billing

Invoices, discounts, tax and customer statements.

    python -m pytest -q

All money amounts are floats in the invoice currency, rounded to cents with `billing.money.round_money`.
