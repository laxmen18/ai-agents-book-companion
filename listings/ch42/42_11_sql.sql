WITH due AS (
    SELECT timer_id, run_id, kind, payload FROM timers
    WHERE NOT fired AND fire_at <= now()
    ORDER BY fire_at LIMIT 500 FOR UPDATE SKIP LOCKED),
woken AS (
    UPDATE runs SET resume_at = now()
    FROM due WHERE runs.run_id = due.run_id AND runs.status = 'suspended')
UPDATE timers SET fired = true
WHERE timer_id IN (SELECT timer_id FROM due)
RETURNING run_id, kind, payload;
