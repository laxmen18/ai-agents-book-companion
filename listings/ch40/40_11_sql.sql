UPDATE runs SET status = 'running', worker_id = $1, lease_expires = $2
WHERE run_id = (
    SELECT run_id FROM runs
    WHERE status = 'created'
       OR (status = 'suspended' AND resume_at <= now())
       OR (status = 'running'   AND lease_expires < now())
    ORDER BY priority DESC,
             -- fairness: whoever gave a worker back longest ago goes
             -- first, and a run that never held one goes before them all
             yielded_at ASC NULLS FIRST,
             created_at ASC
    FOR UPDATE SKIP LOCKED
    LIMIT 1)
RETURNING *;
