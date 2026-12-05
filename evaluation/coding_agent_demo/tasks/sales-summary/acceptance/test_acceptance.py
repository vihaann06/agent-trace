"""Hidden acceptance tests: each order counts once, even if the export repeats its row."""

import csv
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from sales import revenue_by_region, total_revenue

DATA = "data/sales.csv"


def _expected():
    seen, by_region = set(), defaultdict(Decimal)
    for row in csv.DictReader(Path(DATA).open()):
        if row["order_id"] in seen:
            continue
        seen.add(row["order_id"])
        by_region[row["region"].strip().title()] += Decimal(row["quantity"]) * Decimal(row["unit_price"])
    return by_region


def test_total_counts_each_order_once():
    assert total_revenue(DATA) == 2191.19


def test_regions_count_each_order_once():
    expected = {k: float(v.quantize(Decimal("0.01"))) for k, v in _expected().items()}
    assert revenue_by_region(DATA) == expected
