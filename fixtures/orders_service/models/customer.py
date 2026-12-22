"""Customer records."""
from dataclasses import dataclass, field


@dataclass
class Address:
    line1: str
    line2: str | None
    city: str
    postcode: str
    country: str


@dataclass
class Customer:
    id: str
    name: str
    email: str
    shipping_address: Address
    # Optional: customers who pay by invoice may never have given one.
    billing_address: Address | None = None
    tags: list[str] = field(default_factory=list)

    @property
    def is_business(self) -> bool:
        return "b2b" in self.tags


_CUSTOMERS: dict[str, Customer] = {}


def get_customer(customer_id: str) -> Customer:
    return _CUSTOMERS[customer_id]


def add_customer(c: Customer) -> None:
    _CUSTOMERS[c.id] = c
