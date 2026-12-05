import pytest

from warehouse import errors, orders, reports
from warehouse.inventory import Inventory, load_csv
from warehouse.models import Movement


@pytest.fixture
def inv():
    inv = Inventory()
    inv.add_item("BOLT", "Bolt", 0.5)
    inv.add_item("NUT", "Nut", 0.25)
    inv.add_item("SAW", "Hand saw", 18.0)
    return inv


def test_every_unit(inv):
    inv.receive("BOLT", 1, unit="each")
    inv.receive("BOLT", 1, unit="pair")
    inv.receive("BOLT", 1, unit="dozen")
    inv.receive("BOLT", 2, unit="case")
    assert inv.get("BOLT").quantity == 1 + 2 + 12 + 48


def test_ship_cases(inv):
    inv.receive("NUT", 100)
    inv.ship("NUT", 1, unit="case")
    assert inv.get("NUT").quantity == 76
    assert inv.history("NUT")[-1] == Movement("ship", "NUT", 24)


@pytest.mark.parametrize("quantity", [0, -1, 1.5, "2"])
def test_bad_quantities(inv, quantity):
    with pytest.raises(ValueError):
        inv.receive("BOLT", quantity)


def test_insufficient_stock_leaves_stock_and_history(inv):
    inv.receive("NUT", 1, unit="dozen")
    with pytest.raises(errors.InsufficientStock):
        inv.ship("NUT", 1, unit="case")
    assert inv.get("NUT").quantity == 12 and len(inv.history()) == 1


def test_movement_is_frozen():
    with pytest.raises(Exception):
        Movement("receive", "X", 1).quantity = 2


def test_reports(inv):
    inv.receive("BOLT", 5)
    inv.receive("NUT", 4)
    assert reports.low_stock(inv) == ["NUT", "SAW"]
    assert reports.stock_value(inv) == 3.5


def test_orders(inv):
    assert orders.order_total(inv, [("NUT", 3)], vat_class="reduced") == 0.79
    with pytest.raises(ValueError):
        orders.order_total(inv, [("NUT", 3)], vat_class="nope")
    assert orders.refund(inv, "BOLT", 4) == 1.7
    assert inv.get("BOLT").quantity == 4


def test_csv_import():
    import pathlib

    import warehouse
    path = pathlib.Path(warehouse.__file__).parent.parent / "data" / "stock.csv"
    inv = load_csv(path)
    assert inv.get("BOLT-M6").quantity == 400 and inv.get("GLUE-50").unit_price == 4.25
    assert reports.low_stock(inv) == ["GLUE-50", "WASH-M6"]
