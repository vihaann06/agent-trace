"""Hidden acceptance tests: every rate in data/rates.csv, both directions."""

import csv
from pathlib import Path

import pytest

from fx import convert
from fx.rates import RATES

ROWS = [(r["currency"], float(r["per_usd"])) for r in csv.DictReader(Path("data/rates.csv").open())]


def test_rates_match_the_csv():
    assert RATES == dict(ROWS)


@pytest.mark.parametrize("currency, per_usd", ROWS)
def test_convert_both_ways(currency, per_usd):
    assert convert(100, "USD", currency) == round(100 * per_usd, 2)
    assert convert(round(100 * per_usd, 2), currency, "USD") == pytest.approx(100.0, abs=0.01)
