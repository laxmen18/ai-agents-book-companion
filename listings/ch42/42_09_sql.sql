UPDATE timers SET fired = true
WHERE timer_id IN (SELECT timer_id FROM timers
                   WHERE NOT fired AND fire_at <= now()
                   ORDER BY fire_at LIMIT 500 FOR UPDATE SKIP LOCKED)
RETURNING run_id, kind, payload;
