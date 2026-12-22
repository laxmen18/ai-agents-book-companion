import re

FIELDS = {"invoice_id", "amount", "reason"}
REASONS = {"duplicate_charge", "service_outage", "goodwill"}

def validate_refund(data: object) -> list[str]:
    if not isinstance(data, dict):
        return ["body must be a JSON object"]
    errors = [f"missing field: {name}" for name in sorted(FIELDS - data.keys())]
    errors += [f"unexpected field: {name}" for name in sorted(data.keys() - FIELDS)]
    # A missing field is already reported above, so check a harmless stand-in.
    invoice_id = data.get("invoice_id", "INV-0")
    if not isinstance(invoice_id, str) or not re.fullmatch(r"INV-[0-9]+", invoice_id):
        errors.append("invoice_id must look like INV-1042")
    amount = data.get("amount", 1)
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0:
        errors.append("amount must be a number greater than 0")
    if data.get("reason", "goodwill") not in REASONS:
        errors.append(f"reason must be one of {sorted(REASONS)}")
    return errors

print(validate_refund({"invoice_id": "INV-1042", "amount": 49.0, "reason": "goodwill"}))
for problem in validate_refund({"invoice_id": "1042", "amount": "49", "urgent": True}):
    print(problem)
