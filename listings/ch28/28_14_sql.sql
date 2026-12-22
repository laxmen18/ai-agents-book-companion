CREATE TABLE user_profile (
    principal      TEXT PRIMARY KEY,
    display_name   TEXT,
    timezone       TEXT,
    units          TEXT CHECK (units IN ('metric','imperial')),
    tone           TEXT CHECK (tone IN ('brief','standard','detailed')),
    languages      TEXT[],
    working_hours  JSONB,
    do_not         TEXT[],                 -- explicit prohibitions
    notes          TEXT CHECK (length(notes) <= 500),
    updated_at     TIMESTAMPTZ NOT NULL,
    updated_by     TEXT NOT NULL           -- 'user' or 'agent'
);
