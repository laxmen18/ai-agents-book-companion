from dataclasses import dataclass, field

@dataclass
class Ticket:
    ticket_id: str
    body: str
    tags: list[str] = field(default_factory=list)

@dataclass(frozen=True)
class Refund:
    invoice_id: str
    amount: float

ticket = Ticket("T-901", "I was charged twice for March.")
ticket.tags.append("billing")
print(ticket)

refund = Refund("INV-1042", 49.0)
print(refund == Refund("INV-1042", 49.0))
# refund.amount = 4900.0  # raises FrozenInstanceError
