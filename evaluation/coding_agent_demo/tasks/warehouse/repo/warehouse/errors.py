"""Errors raised by the warehouse package."""


class WarehouseError(Exception):
    """Base class for warehouse errors."""


class UnknownSku(WarehouseError, KeyError):
    """No item with this sku."""
