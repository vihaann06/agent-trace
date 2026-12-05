import pytest

from warehouse.inventory import Inventory


@pytest.fixture
def inv():
    inv = Inventory()
    inv.add_item("BOLT", "Bolt", 0.5)
    inv.add_item("NUT", "Nut", 0.25)
    inv.add_item("SAW", "Hand saw", 18.0)
    return inv
