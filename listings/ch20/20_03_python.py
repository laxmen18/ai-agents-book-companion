def idempotency_key(run_id: str, call: ToolCall) -> str:
    """Stable across retries of the same logical action, different across
    two deliberate calls with the same arguments."""
    canonical = json.dumps(call.arguments, sort_keys=True, separators=(",", ":"))
    return sha256(f"{run_id}:{call.id}:{call.name}:{canonical}".encode()).hexdigest()
