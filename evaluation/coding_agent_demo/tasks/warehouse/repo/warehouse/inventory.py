"""The inventory: items and their stock."""

from .errors import UnknownSku
from .models import Item


class Inventory:
    def __init__(self):
        self._items: dict[str, Item] = {}

    def add_item(self, sku: str, name: str, unit_price: float) -> Item:
        if sku in self._items:
            raise ValueError(f"duplicate sku: {sku}")
        item = self._items[sku] = Item(sku, name, unit_price)
        return item

    def get(self, sku: str) -> Item:
        try:
            return self._items[sku]
        except KeyError:
            raise UnknownSku(sku) from None

    def items(self) -> list[Item]:
        return list(self._items.values())

    def receive(self, sku: str, quantity: int) -> None:
        """Add stock."""
        self.get(sku).quantity += quantity

    def ship(self, sku: str, quantity: int) -> None:
        """Remove stock."""
        self.get(sku).quantity -= quantity
