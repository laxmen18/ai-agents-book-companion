CREATE TABLE episodes (
    episode_id      TEXT PRIMARY KEY,
    principal       TEXT NOT NULL,
    task_summary    TEXT NOT NULL,          -- one sentence; this is embedded
    outcome         TEXT NOT NULL           -- succeeded|failed|abandoned
                    CHECK (outcome IN ('succeeded','failed','abandoned')),
    failure_reason  TEXT,
    actions         JSONB NOT NULL,         -- tool names, in order
    cost_usd        NUMERIC(10,4),
    duration_s      INTEGER,
    trace_id        TEXT,                   -- section 11.3.1; NOT the transcript
    at              TIMESTAMPTZ NOT NULL
);
CREATE INDEX ON episodes (principal, at DESC);

CREATE TABLE semantic_memories (
    memory_id       TEXT PRIMARY KEY,
    subject         TEXT NOT NULL,          -- 'user:u_331', 'org:o_12'
    kind            TEXT NOT NULL           -- fact|preference|state
                    CHECK (kind IN ('fact','preference','state')),
    text            TEXT NOT NULL,
    source          TEXT NOT NULL           -- user_stated|extracted|system
                    CHECK (source IN ('user_stated','extracted','system')),
    confidence      REAL NOT NULL DEFAULT 1.0,
    asserted_at     TIMESTAMPTZ NOT NULL,
    valid_until     TIMESTAMPTZ,            -- for kind='state'
    superseded_by   TEXT REFERENCES semantic_memories(memory_id),
    last_used_at    TIMESTAMPTZ,
    use_count       INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX ON semantic_memories (subject, kind)
    WHERE superseded_by IS NULL;            -- supersession is soft deletion

CREATE TABLE procedures (
    procedure_id    TEXT PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    preconditions   JSONB NOT NULL,
    steps           JSONB NOT NULL,
    uses            INTEGER NOT NULL DEFAULT 0,
    successes       INTEGER NOT NULL DEFAULT 0,
    expires_at      TIMESTAMPTZ,            -- section 28.3's stale-workaround guard
    author          TEXT NOT NULL           -- 'human' or 'mined'
);

-- The table that makes deletion real.
CREATE TABLE derivations (
    derived_id      TEXT NOT NULL,
    derived_kind    TEXT NOT NULL,          -- 'semantic'|'procedure'
    source_id       TEXT NOT NULL,
    source_kind     TEXT NOT NULL,          -- 'episode'|'semantic'
    created_at      TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (derived_id, source_id)
);
CREATE INDEX ON derivations (source_id);    -- "what came from this?"
