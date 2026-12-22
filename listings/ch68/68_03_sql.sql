CREATE TABLE eval_run (
    run_id        TEXT PRIMARY KEY,
    batch_id      TEXT NOT NULL,      -- one invocation of the harness
    suite         TEXT NOT NULL,      -- 'support-core@2026-09'
    task_id       TEXT NOT NULL,
    seed          INTEGER NOT NULL,
    config_id     TEXT NOT NULL,      -- hash of prompt+model+tools+policy versions
    mode          TEXT NOT NULL,      -- 'live' | 'replay'
    status        TEXT NOT NULL,      -- 'completed' | 'agent_error' | 'infra_error' | 'timeout'
    attempt       INTEGER NOT NULL DEFAULT 1,
    started_at    TIMESTAMPTZ NOT NULL,
    wall_s        REAL,
    input_tokens  INTEGER, output_tokens INTEGER, cached_tokens INTEGER,
    tool_cost_usd REAL,
    trace_uri     TEXT,               -- full trace, object storage
    snapshot_uri  TEXT                -- final environment state, object storage
);

CREATE TABLE eval_score (
    run_id          TEXT REFERENCES eval_run(run_id),
    scorer          TEXT NOT NULL,    -- 'refund_state'
    scorer_version  INTEGER NOT NULL,
    value           REAL,             -- 0..1, or a raw number for efficiency scorers
    passed          BOOLEAN,
    is_gate         BOOLEAN NOT NULL, -- an invariant: failing it fails the run
    detail          JSONB,
    scored_at       TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (run_id, scorer, scorer_version)
);

CREATE TABLE eval_config (
    config_id  TEXT PRIMARY KEY,
    prompt_ver TEXT, model TEXT, tools_ver TEXT, policy_ver TEXT,
    harness_ver TEXT, created_at TIMESTAMPTZ
);
