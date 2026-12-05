"""Settings shared by the warehouse modules."""

# units a quantity can be given in, and how many single items each one is
UNIT_FACTORS = {"each": 1, "pair": 2, "dozen": 12, "case": 24}

# an item is low on stock below this many single items
LOW_STOCK_THRESHOLD = 5

# VAT by class of goods
VAT_RATES = {"standard": 0.20, "reduced": 0.05, "zero": 0.0}

# share of a refund kept to cover restocking
RESTOCK_FEE_RATE = 0.15

CURRENCY = "USD"
