CREATE TABLE agent_runs (
    run_id       TEXT PRIMARY KEY,
    trace_id     TEXT NOT NULL,
    tenant       TEXT NOT NULL,
    principal    TEXT NOT NULL,
    task_kind    TEXT NOT NULL,
    config_id    TEXT NOT NULL,        -- prompt + model + tools + policy versions
    started_at   TIMESTAMPTZ NOT NULL,
    ended_at     TIMESTAMPTZ,
    outcome      TEXT,                 -- success | failure | escalated | cancelled
    stop_reason  TEXT,
    steps        INTEGER,
    input_tokens BIGINT, output_tokens BIGINT, cached_tokens BIGINT,
    cost_usd     NUMERIC(12,5),
    parent_run   TEXT                  -- set for sub-agents
);

CREATE TABLE agent_spans (
    span_id      TEXT PRIMARY KEY,
    trace_id     TEXT NOT NULL,
    parent_id    TEXT,
    run_id       TEXT NOT NULL,
    step         INTEGER,
    kind         TEXT NOT NULL,
    name         TEXT NOT NULL,
    started_at   TIMESTAMPTZ NOT NULL,
    duration_ms  REAL NOT NULL,
    status       TEXT NOT NULL,
    error        TEXT,
    input_tokens INTEGER, output_tokens INTEGER, cached_tokens INTEGER,
    attributes   JSONB NOT NULL,
    payload_ref  TEXT
);
CREATE INDEX spans_by_run  ON agent_spans (run_id, step, started_at);
CREATE INDEX spans_by_kind ON agent_spans (kind, name, started_at);
CREATE INDEX spans_errors  ON agent_spans (started_at) WHERE status = 'error';

CREATE TABLE agent_events (
    trace_id TEXT NOT NULL, span_id TEXT NOT NULL, run_id TEXT NOT NULL,
    step INTEGER, at TIMESTAMPTZ NOT NULL, name TEXT NOT NULL,
    attributes JSONB NOT NULL
);
CREATE INDEX events_by_name ON agent_events (name, at);
