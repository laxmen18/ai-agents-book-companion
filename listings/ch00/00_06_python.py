class RefundError(Exception):
    """The refund was understood but cannot be issued."""

def refund_invoice(invoice: dict, amount: float) -> str:
    if amount <= 0:
        raise ValueError(f"amount must be positive, got {amount}")
    if amount > invoice["amount"]:
        raise RefundError(f"{amount} is more than the invoice's {invoice['amount']}")
    return f"refunded {amount} on {invoice['id']}"

invoice = {"id": "INV-1042", "amount": 49.0}
for amount in (49.0, 120.0, -5.0):
    try:
        print(refund_invoice(invoice, amount))
    except RefundError as error:
        print("refused:", error)
    except ValueError as error:
        print("bad input:", error)
    finally:
        print("  checked", amount)
