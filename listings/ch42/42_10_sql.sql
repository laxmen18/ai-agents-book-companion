CREATE TABLE timers (
    timer_id    TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,
    fire_at     TIMESTAMPTZ NOT NULL,
    kind        TEXT NOT NULL,    -- deadline|poll|reminder|escalation
    payload     JSONB,
    fired       BOOLEAN NOT NULL DEFAULT false
);
CREATE INDEX ON timers (fire_at) WHERE NOT fired;
