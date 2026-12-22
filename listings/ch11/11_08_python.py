def call_fingerprint(call) -> str:
    """Identify a tool call by what it does, not by its call id."""
    canonical = json.dumps(call.arguments, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{call.name}:{canonical}".encode()).hexdigest()[:16]
