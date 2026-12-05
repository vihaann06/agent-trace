from shipping import shipping_cost


def test_small_order():
    assert shipping_cost(10.0) == 5.99


def test_small_order_express():
    assert shipping_cost(10.0, express=True) == 17.99
