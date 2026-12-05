# Implement the sales summary

Implement `total_revenue(path)` and `revenue_by_region(path)` in `sales/summary.py`. They read a
sales CSV like `data/sales.csv` (columns order_id, customer_id, region, product, quantity, unit_price).
A row's revenue is quantity × unit_price. Region names have stray whitespace and inconsistent
capitalization: normalize them (strip, then title case). Round money to 2 decimals. Make the tests pass.
