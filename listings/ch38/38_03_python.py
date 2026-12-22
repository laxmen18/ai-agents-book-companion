@dataclass
class Lease:
    run_id: str
    worker_id: str
    expires_at: float          # renewed by the worker every few seconds

def reap(store, now: float, max_reclaims: int = 3) -> list[str]:
    """Find runs whose worker stopped renewing. Run this every few seconds
    from every worker; it is idempotent and cheap."""
    reaped = []
    for run in store.running_with_expired_lease(now):
        run.reclaims += 1
        if run.reclaims > max_reclaims:
            # It has killed three workers. Something about this run is
            # fatal; do not feed it a fourth.
            store.transition(run.id, RunStatus.REAPED,
                             reason=f"reclaimed {run.reclaims} times")
            reaped.append(run.id)
        else:
            store.transition(run.id, RunStatus.SUSPENDED,
                             reason="lease expired; requeued")
    return reaped
