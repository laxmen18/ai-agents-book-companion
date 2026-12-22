def archive_sweep(stores, unused_days: int = 365) -> int:
    cutoff = time.time() - unused_days * 86400
    stale = stores.semantic.query(
        "last_used_at < %s AND asserted_at < %s AND source = 'extracted' "
        "AND kind != 'preference'", (cutoff, cutoff))
    return stores.semantic.archive([m.memory_id for m in stale])
