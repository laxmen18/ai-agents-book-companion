CREATE TABLE graph_nodes (
    run_id       TEXT NOT NULL,
    node_id      TEXT NOT NULL,
    status       TEXT NOT NULL,      -- in_flight|done|failed|skipped|needs_human|approved
    attempts     INTEGER NOT NULL DEFAULT 0,
    rounds       INTEGER NOT NULL DEFAULT 0,
    content_key  TEXT,               -- section 40.6.1: stored when it ran
    started_at   TIMESTAMPTZ,
    finished_at  TIMESTAMPTZ,
    outcome      JSONB,              -- small; the artifacts are references
    child_run_id TEXT,               -- section 40.5
    PRIMARY KEY (run_id, node_id)
);

CREATE TABLE graph_artifacts (
    run_id      TEXT NOT NULL,
    name        TEXT NOT NULL,
    produced_by TEXT NOT NULL,       -- node_id
    uri         TEXT NOT NULL,       -- blob store
    sha256      TEXT NOT NULL,
    bytes       BIGINT NOT NULL,
    PRIMARY KEY (run_id, name)
);
