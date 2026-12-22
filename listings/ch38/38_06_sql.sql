UPDATE runs SET status = 'running', worker_id = $1, lease_expires = $2
WHERE id = (SELECT id FROM runs
            WHERE status = 'created'
               OR (status = 'suspended' AND resume_at <= now())
               OR (status = 'running' AND lease_expires < now())
            ORDER BY priority DESC, created_at
            FOR UPDATE SKIP LOCKED
            LIMIT 1)
RETURNING *;
