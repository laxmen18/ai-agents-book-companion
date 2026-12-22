CREATE TABLE session_turns (
    session_id   uuid        NOT NULL,
    turn         int         NOT NULL,
    run_id       uuid        NOT NULL,
    principal    text        NOT NULL,
    role         text        NOT NULL CHECK (role IN ('user', 'assistant')),
    content      text        NOT NULL,
    pinned       jsonb       NOT NULL DEFAULT '[]',   -- facts that survive compaction
    perm_tags    text[]      NOT NULL DEFAULT '{}',   -- derived-content tags (§83.3.4)
    tokens       int         NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, turn)
);

CREATE TABLE session_summaries (             -- compaction output (§27.3)
    session_id   uuid        NOT NULL,
    through_turn int         NOT NULL,        -- summarises turns 1..through_turn
    summary      text        NOT NULL,
    source_hash  text        NOT NULL,        -- hash of the turns it summarised
    created_at   timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, through_turn)
);
