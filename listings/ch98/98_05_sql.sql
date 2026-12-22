-- commit_step: one transaction per transition. Parameters from the kernel.
BEGIN;

-- 1. Fencing: only the current lease holder may commit (§42.2).
UPDATE runs
   SET state = $new_state, step = $step, seq = $seq,
       budget_spent = $spent, resume = $resume, updated_at = now()
 WHERE run_id = $run_id AND lease_epoch = $epoch
RETURNING run_id;                      -- zero rows => LeaseLost; ROLLBACK

-- 2. Events, append-only; (run_id, seq) is the primary key.
INSERT INTO run_events (run_id, seq, kind, body)
SELECT $run_id, s, k, b FROM unnest($seqs, $kinds, $bodies) AS t(s, k, b);

-- 3. Effect records; the unique idempotency key is the dedup (§39.3.1).
INSERT INTO effects (run_id, step, tool, idem_key, status, result_ref)
SELECT * FROM unnest($eff_run, $eff_step, $eff_tool, $eff_key, $eff_status, $eff_ref)
ON CONFLICT (idem_key) DO UPDATE
   SET status = EXCLUDED.status, result_ref = EXCLUDED.result_ref
 WHERE effects.status <> 'done';       -- never overwrite a completed effect

-- 4. The continuation, in the same transaction (the outbox).
INSERT INTO work_queue (run_id, class, not_before, priority)
SELECT $run_id, $class, $not_before, $priority
 WHERE $enqueue_next;

COMMIT;
