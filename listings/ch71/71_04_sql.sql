SELECT step,
       (attributes->>'total_tokens')::int AS tokens,
       (attributes->>'total_tokens')::int
         - LAG((attributes->>'total_tokens')::int) OVER (ORDER BY step) AS delta,
       jsonb_array_length(attributes->'dropped') AS n_dropped
FROM agent_spans
WHERE run_id = :run_id AND kind = 'context'
ORDER BY step;
