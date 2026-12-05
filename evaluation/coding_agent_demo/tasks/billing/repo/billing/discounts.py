"""Discount codes."""

# code -> ("percent", percent off) or ("fixed", amount off)
CODES = {
    "SAVE10": ("percent", 10),
    "HALF": ("percent", 50),
    "TAKE5": ("fixed", 5.0),
}


def discount_for(code, subtotal):
    """BILL-203."""
    raise NotImplementedError
