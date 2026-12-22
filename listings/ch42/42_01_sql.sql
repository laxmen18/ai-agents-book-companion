-- Claim: atomic, skips contended rows, returns at most one run.
UPDATE runs SET status = 'running', worker_id = $1, lease_expires = $2,
                seq = seq + 1                    -- the claim is an event too
WHERE run_id = (
    SELECT run_id FROM runs
    WHERE ((status = 'created'   AND (resume_at IS NULL OR resume_at <= now()))
        OR (status = 'suspended' AND resume_at <= now())
        OR (status = 'running'   AND lease_expires < now()))
      AND class = ANY($3)                                             -- 42.3.1
      AND tenant_id NOT IN (SELECT tenant_id FROM tenants_at_concurrency_cap)  -- 42.3.2
    ORDER BY priority DESC, yielded_at ASC NULLS FIRST, created_at
    FOR UPDATE SKIP LOCKED
    LIMIT 1)
RETURNING *;
