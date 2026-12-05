"""Invoices and their lines."""

from dataclasses import dataclass, field

from .money import round_money


@dataclass
class Line:
    description: str
    unit_price: float
    quantity: int = 1

    def total(self) -> float:
        """BILL-202."""
        raise NotImplementedError


@dataclass
class Invoice:
    number: str
    customer: str
    lines: list[Line] = field(default_factory=list)

    def add_line(self, description: str, unit_price: float, quantity: int = 1) -> Line:
        line = Line(description, unit_price, quantity)
        self.lines.append(line)
        return line

    def subtotal(self) -> float:
        return sum(line.unit_price * line.quantity for line in self.lines)

    def total(self, region: str, code: str | None = None) -> float:
        """BILL-205."""
        raise NotImplementedError


def credit_note(original: Invoice, number: str) -> Invoice:
    """BILL-206."""
    raise NotImplementedError
