from sales import revenue_by_region, total_revenue

DATA = "data/sales.csv"


def test_regions_are_normalized():
    assert set(revenue_by_region(DATA)) == {"North", "South", "East", "West"}


def test_total_is_a_rounded_amount():
    total = total_revenue(DATA)
    assert isinstance(total, float) and total > 0 and round(total, 2) == total
