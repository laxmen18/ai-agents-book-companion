def render_conflict(a: MemoryRecord, b: MemoryRecord) -> str:
    return (f"CONFLICTING MEMORIES (unresolved, both from the user)\n"
            f"  [{fmt(a.asserted_at)}] {a.text}\n"
            f"  [{fmt(b.asserted_at)}] {b.text}\n"
            f"  Do not assume either. Ask, or proceed without this.")
