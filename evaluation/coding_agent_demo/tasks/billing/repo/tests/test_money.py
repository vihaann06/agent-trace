from billing.money import round_money


def test_round_money():
    assert round_money(1.234) == 1.23
    assert round_money(19.999) == 20.0
