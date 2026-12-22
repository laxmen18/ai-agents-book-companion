CREATE TABLE runs (
    run_id          TEXT PRIMARY KEY,
    task_id         TEXT NOT NULL,
    session_id      TEXT,
    principal       TEXT NOT NULL,
    status          TEXT NOT NULL,
    machine         TEXT NOT NULL,          -- section 18.2.3's S
    seq             BIGINT NOT NULL,        -- last applied event
    snapshot_seq    BIGINT NOT NULL DEFAULT 0,
    schema_version  INTEGER NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 0,
    resume_at       TIMESTAMPTZ,            -- for SUSPENDED on a timer
    resume_key      TEXT,                   -- for SUSPENDED on a webhook
    worker_id       TEXT,
    lease_expires   TIMESTAMPTZ,
    reclaims        INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL
);
-- The claim query of section 38.5 lives on this index.
CREATE INDEX runs_claimable ON runs (priority DESC, created_at)
    WHERE status IN ('created', 'suspended', 'running');
CREATE INDEX runs_by_resume_key ON runs (resume_key) WHERE resume_key IS NOT NULL;

CREATE TABLE run_events (
    run_id     TEXT NOT NULL REFERENCES runs(run_id),
    seq        BIGINT NOT NULL,
    kind       TEXT NOT NULL,
    payload    JSONB NOT NULL,
    at         TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE run_snapshots (
    run_id     TEXT NOT NULL REFERENCES runs(run_id),
    seq        BIGINT NOT NULL,
    state      JSONB NOT NULL,              -- disposable; section 39.3.2
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE run_effects (
    run_id           TEXT NOT NULL,
    idempotency_key  TEXT NOT NULL,
    step             INTEGER NOT NULL,
    tool             TEXT NOT NULL,
    effect_class     TEXT NOT NULL,
    status           TEXT NOT NULL,         -- intent | ok | failed | unknown
    fingerprint      TEXT NOT NULL,
    at               TIMESTAMPTZ NOT NULL,
    finished_at      TIMESTAMPTZ,
    result_sha256    TEXT,                  -- the observation, by reference
    PRIMARY KEY (run_id, idempotency_key)   -- the dedup constraint itself
);
-- The reconciliation sweep of section 23.5 rides this one.
CREATE INDEX effects_dangling ON run_effects (at)
    WHERE status = 'intent';
