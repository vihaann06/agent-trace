"""Revenue summaries of a sales CSV export."""


def total_revenue(path: str) -> float:
    """Total revenue in the export, rounded to cents."""
    raise NotImplementedError


def revenue_by_region(path: str) -> dict[str, float]:
    """Revenue per normalized region name, rounded to cents."""
    raise NotImplementedError
