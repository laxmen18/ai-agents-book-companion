def once(key: str, ttl_s: int, fn):
    """Returns (result, was_cached). Insert-first, so the race is closed
    by the unique constraint rather than by a check-then-act."""
    try:
        db.execute("INSERT INTO tool_dedup(key, state, expires_at) "
                   "VALUES (?, 'in_flight', ?)", (key, now() + ttl_s))
    except UniqueViolation:
        row = db.fetch_one("SELECT state, result FROM tool_dedup WHERE key=?",
                           (key,))
        if row.state == "done":
            return row.result, True
        # 'in_flight': another attempt is running or died mid-call. This is
        # section 24.1's AMBIGUOUS, and it must not be resolved by guessing.
        raise InFlight(key)
    result = fn()
    db.execute("UPDATE tool_dedup SET state='done', result=? WHERE key=?",
               (result, key))
    return result, False
