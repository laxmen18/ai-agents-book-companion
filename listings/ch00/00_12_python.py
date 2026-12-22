from dataclasses import dataclass

@dataclass
class Invoice:
    invoice_id: str
    amount: float
    refunded: float = 0.0

    @property
    def balance(self) -> float:
        return self.amount - self.refunded

invoice = Invoice("INV-1042", 49.0)
invoice.refunded = 20.0
print(invoice.balance)
