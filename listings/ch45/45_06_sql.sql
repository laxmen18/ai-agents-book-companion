CREATE TABLE facts (
    fact_id     BIGSERIAL PRIMARY KEY,
    subject     TEXT NOT NULL,
    predicate   TEXT NOT NULL,
    object      JSONB NOT NULL,
    valid_from  TIMESTAMPTZ NOT NULL,       -- true in the world from
    valid_to    TIMESTAMPTZ,                -- NULL = still true
    tx_from     TIMESTAMPTZ NOT NULL DEFAULT now(),   -- we knew it from
    tx_to       TIMESTAMPTZ,                -- NULL = still believed
    source      TEXT NOT NULL               -- section 29.4's provenance
);
CREATE INDEX ON facts (subject, predicate, valid_from DESC);
