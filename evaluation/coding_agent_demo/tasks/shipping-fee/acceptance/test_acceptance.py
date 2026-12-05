"""Hidden acceptance tests: the rules exactly as SPEC.md states them."""

import pytest

from shipping import shipping_cost


@pytest.mark.parametrize("subtotal, express, fee", [
    (10.0, False, 5.99), (49.99, False, 5.99), (50.0, False, 0.0), (75.0, False, 0.0),
    (10.0, True, 17.99), (60.0, True, 12.0), (150.0, True, 12.0),
])
def test_fee(subtotal, express, fee):
    assert shipping_cost(subtotal, express=express) == fee
