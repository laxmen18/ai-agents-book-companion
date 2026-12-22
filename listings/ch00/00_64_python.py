import hashlib

def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()

print(fingerprint("Refund invoice INV-2041: $49.00"))
print(fingerprint("Refund invoice INV-2041: $49.00"))
print(fingerprint("Refund invoice INV-2041: $94.00"))
