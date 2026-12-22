-- commit_step: one transaction per transition. Parameters from the kernel.
BEGIN;

-- 1. The fence (§42.2): the sequence number this worker read, and this worker.
UPDATE runs
   SET status = $status, machine = $machine, seq = $seq,
       resume_at = $resume_at, resume_key = $resume_key, updated_at = now()
 WHERE run_id = $run_id AND seq = $expected_seq AND worker_id = $worker_id
RETURNING run_id;                      -- zero rows => ConcurrentModification; ROLLBACK

-- 2. Events, append-only; (run_id, seq) is the primary key.
INSERT INTO run_events (run_id, seq, kind, payload, at)
SELECT $run_id, s, k, p, now() FROM unnest($seqs, $kinds, $payloads) AS t(s, k, p);

-- 3. Effect records; the key is the dedup constraint itself (§39.3.3).
INSERT INTO run_effects (run_id, idempotency_key, step, tool, effect_class,
                         status, fingerprint, at, finished_at, result_sha256)
SELECT $run_id, k, $step, t, c, s, f, now(), d, r
  FROM unnest($eff_key, $eff_tool, $eff_class, $eff_status, $eff_print, $eff_done, $eff_sha)
       AS e(k, t, c, s, f, d, r)
ON CONFLICT (run_id, idempotency_key) DO UPDATE
   SET status = EXCLUDED.status, finished_at = EXCLUDED.finished_at,
       result_sha256 = EXCLUDED.result_sha256
 WHERE run_effects.status <> 'ok';     -- never reopen a completed effect

-- 4. The continuation, in the same transaction (the outbox). At most one
--    item per run: a step that suspends or ends the run leaves none.
DELETE FROM work_queue WHERE run_id = $run_id;
INSERT INTO work_queue (run_id, class, not_before, priority)
SELECT $run_id, $class, $not_before, $priority
 WHERE $enqueue_next;

COMMIT;
