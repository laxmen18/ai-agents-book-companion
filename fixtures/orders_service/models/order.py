"""Order records."""
from dataclasses import dataclass, field
from datetime import date


@dataclass
class OrderLine:
    sku: str
    quantity: int
    unit_price_cents: int

    @property
    def total_cents(self) -> int:
        return self.quantity * self.unit_price_cents


@dataclass
class Order:
    id: str
    customer_id: str
    placed_on: date
    lines: list[OrderLine] = field(default_factory=list)
    status: str = "open"

    @property
    def total_cents(self) -> int:
        return sum(l.total_cents for l in self.lines)


_ORDERS: dict[str, Order] = {}


def get_order(order_id: str) -> Order:
    return _ORDERS[order_id]


def orders_for(customer_id: str) -> list[Order]:
    return [o for o in _ORDERS.values() if o.customer_id == customer_id]


def add_order(o: Order) -> None:
    _ORDERS[o.id] = o
