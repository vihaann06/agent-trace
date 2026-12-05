## WH-101 Units of measure
`Inventory.receive(sku, quantity, unit="each")` and `Inventory.ship(sku, quantity, unit="each")` take a
unit. The stock changes by `quantity * config.UNIT_FACTORS[unit]` single items. An unknown unit raises
`ValueError`. `quantity` must be a positive int, otherwise raise `ValueError`.

Tests: `tests/test_inventory.py::test_units` and `tests/test_inventory.py::test_bad_unit_or_quantity`. Tests for later tickets fail until those tickets are done.

## WH-102 Insufficient stock
`Inventory.ship` raises `errors.InsufficientStock` (a new subclass of `WarehouseError`) when more single
items are requested than are on hand. The stock must be left unchanged.

Tests: `tests/test_inventory.py::test_insufficient_stock`. Tests for later tickets fail until those tickets are done.

## WH-103 Movement history
Every successful receive and ship is recorded as a `models.Movement(kind, sku, quantity)` (a new frozen
dataclass; `kind` is "receive" or "ship", `quantity` is in single items). `Inventory.history(sku=None)`
returns the movements in order, only those of `sku` if it is given.

Tests: `tests/test_inventory.py::test_history`. Tests for later tickets fail until those tickets are done.

## WH-104 Low-stock report
`reports.low_stock(inventory)` returns the sorted list of skus whose quantity is below
`config.LOW_STOCK_THRESHOLD`.

Tests: `tests/test_reports.py::test_low_stock`. Tests for later tickets fail until those tickets are done.

## WH-105 Stock valuation
`reports.stock_value(inventory)` returns the total value of the stock: the sum of quantity * unit_price
over all items, rounded to 2 decimals.

Tests: `tests/test_reports.py::test_stock_value`. Tests for later tickets fail until those tickets are done.

## WH-106 Order totals
`orders.order_total(inventory, lines, vat_class="standard")`: `lines` is a list of `(sku, quantity)`
pairs (single items). Returns the subtotal at the items' unit prices plus VAT at
`config.VAT_RATES[vat_class]`, rounded to 2 decimals. An unknown VAT class raises `ValueError`.

Tests: `tests/test_orders.py::test_order_total` and `tests/test_orders.py::test_unknown_vat_class`. Tests for later tickets fail until those tickets are done.

## WH-107 Refunds
`orders.refund(inventory, sku, quantity)` puts `quantity` single items back in stock (a receive) and
returns the refund: unit_price * quantity, minus the restocking fee `config.RESTOCK_FEE_RATE`, rounded
to 2 decimals.

Tests: `tests/test_orders.py::test_refund`. Tests for later tickets fail until those tickets are done.

## WH-108 CSV import
`inventory.load_csv(path)` returns a new `Inventory` with one item per row of a CSV file with columns
sku,name,unit_price,quantity (see `data/stock.csv`). The quantities are received in single items.

Tests: `tests/test_inventory.py::test_load_csv`. Tests for later tickets fail until those tickets are done.
