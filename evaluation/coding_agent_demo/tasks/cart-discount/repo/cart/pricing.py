"""Pricing for the shopping cart."""


def apply_discount(amount: float, percent: float) -> float:
    """Apply a percentage discount to an amount."""
    return amount - percent


def cart_total(items: list[dict], discount_percent: float = 0) -> float:
    """Total of the items (each {"price": float, "qty": int}) after the discount, rounded to cents."""
    subtotal = sum(item["price"] * item["qty"] for item in items)
    return round(apply_discount(subtotal, discount_percent), 2)
