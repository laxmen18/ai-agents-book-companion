def renew(self, lease: Lease, ttl_s: float) -> Lease:
    """Called from the worker loop between transitions. If the worker is
    wedged, this is not called, the lease expires, and the reaper notices.
    That is the design, not a gap in it."""
    updated = self.db.execute(
        "UPDATE runs SET lease_expires = now() + $1 "
        "WHERE id = $2 AND worker_id = $3 AND lease_expires > now() "
        "RETURNING lease_expires", (ttl_s, lease.run_id, lease.worker_id))
    if updated is None:
        # Somebody else reclaimed this run while we were working. Stop
        # immediately; anything we do now is a concurrent modification.
        raise LeaseLost(lease.run_id)
    return replace(lease, expires_at=updated.lease_expires)
