CREATE TABLE spans (
    day          date        NOT NULL,           -- partition key
    tenant       text        NOT NULL,
    product      text        NOT NULL,
    config_id    text        NOT NULL,           -- the release (§76.3)
    trace_id     text        NOT NULL,
    span_id      text        NOT NULL,
    parent_id    text,
    run_id       text        NOT NULL,
    step         int,
    kind         text        NOT NULL,           -- run, step, context, model, tool, ...
    name         text        NOT NULL,
    started_at   timestamptz NOT NULL,
    ended_at     timestamptz,
    duration_ms  real,
    status       text        NOT NULL,
    outcome      text,                           -- on run spans
    input_tokens int, output_tokens int, cached_tokens int,
    tool         text, tool_version text,        -- on tool spans
    model_id     text, served_by text,           -- on model spans
    payload_ref  text,                           -- segment-hash list (§102.1.1)
    attributes   json                            -- everything else
) PARTITION BY (day) ORDER BY (tenant, product, run_id, started_at);
