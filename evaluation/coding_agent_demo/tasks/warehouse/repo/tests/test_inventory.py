import pytest

from warehouse import errors


def test_receive_and_ship(inv):
    inv.receive("BOLT", 10)
    inv.ship("BOLT", 4)
    assert inv.get("BOLT").quantity == 6


def test_units(inv):
    inv.receive("BOLT", 2, unit="dozen")
    inv.ship("BOLT", 3, unit="pair")
    assert inv.get("BOLT").quantity == 18


def test_bad_unit_or_quantity(inv):
    with pytest.raises(ValueError):
        inv.receive("BOLT", 1, unit="crate")
    with pytest.raises(ValueError):
        inv.receive("BOLT", 0)


def test_insufficient_stock(inv):
    inv.receive("NUT", 3)
    with pytest.raises(errors.InsufficientStock):
        inv.ship("NUT", 4)
    assert inv.get("NUT").quantity == 3
    assert issubclass(errors.InsufficientStock, errors.WarehouseError)


def test_history(inv):
    from warehouse.models import Movement

    inv.receive("BOLT", 5)
    inv.receive("NUT", 1, unit="dozen")
    inv.ship("BOLT", 2)
    assert inv.history() == [Movement("receive", "BOLT", 5), Movement("receive", "NUT", 12), Movement("ship", "BOLT", 2)]
    assert inv.history("NUT") == [Movement("receive", "NUT", 12)]


def test_load_csv(tmp_path):
    from warehouse.inventory import load_csv

    path = tmp_path / "stock.csv"
    path.write_text("sku,name,unit_price,quantity\nA,Thing,1.5,4\nB,Other,2,0\n")
    inv = load_csv(path)
    assert inv.get("A").quantity == 4 and inv.get("A").unit_price == 1.5
    assert inv.get("B").name == "Other"
