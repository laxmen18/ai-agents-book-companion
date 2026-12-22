def stuck(store, for_s: float) -> list[str]:
    """Runs whose lease is alive and whose step counter is not: held by a
    worker that is heartbeating, with no transition committed for `for_s`
    seconds. A heartbeat says the worker exists. This says whether the run
    is going anywhere (42.2)."""
    t = now()
    return [r[0] for r in store.db.execute(
        "SELECT run_id FROM runs WHERE status='running' AND lease_expires >= ? "
        "AND updated_at < ? ORDER BY updated_at", (t, t - for_s))]
