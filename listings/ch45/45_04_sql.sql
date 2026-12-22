CREATE TABLE chunks (
    chunk_id    BIGSERIAL PRIMARY KEY,
    doc_id      TEXT NOT NULL,
    tenant_id   TEXT NOT NULL,
    content     TEXT NOT NULL,
    embedding   vector(1536),
    tsv         tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    meta        JSONB NOT NULL DEFAULT '{}',
    valid_from  TIMESTAMPTZ NOT NULL,
    valid_to    TIMESTAMPTZ                     -- section 45.5
);

CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 200);
CREATE INDEX ON chunks USING gin (tsv);
CREATE INDEX ON chunks (tenant_id, doc_id);
