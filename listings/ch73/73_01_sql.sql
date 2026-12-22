WITH turns AS (
  SELECT run_id, SUM(duration_ms) FILTER (WHERE kind = 'model') AS model_ms,
         SUM(duration_ms) FILTER (WHERE kind = 'tool')  AS tool_ms,
         COUNT(*) FILTER (WHERE kind = 'model')          AS calls,
         SUM(output_tokens)                              AS out_tok,
         COUNT(*) FILTER (WHERE status = 'error')        AS errors
  FROM agent_spans
  WHERE started_at > now() - interval '1 day' AND kind IN ('model', 'tool')
  GROUP BY run_id
), ranked AS (
  SELECT *, NTILE(20) OVER (ORDER BY model_ms + tool_ms) AS bucket FROM turns
)
SELECT bucket = 20 AS slowest_5pct,
       AVG(calls) AS calls, AVG(out_tok) AS output_tokens,
       AVG(tool_ms) / 1000 AS tool_s, AVG(errors) AS errors
FROM ranked GROUP BY 1;
