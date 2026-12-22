def refund(amount: float, reason: str) -> str:
    return f"Refunded ${amount:.2f} ({reason})"

invoice_ids: list[str] = ["INV-1041", "INV-1042"]
charges_by_month: dict[str, int] = {"2026-03": 2, "2026-04": 1}

def find_customer(email: str) -> str | None:
    known = {"ana@example.com": "C-77"}
    return known.get(email)

print(refund(49.0, "duplicate charge"))
print(find_customer("ana@example.com"), find_customer("bo@example.com"))
