SELECT time_bucket('15 minutes', ended_at) AS t, product, config_id,
       avg((outcome = 'answered')::int)    AS success,
       avg((outcome = 'escalated')::int)   AS escalated,
       avg((outcome IN ('failed', 'budget_exhausted'))::int) AS failed,
       count(*) AS runs
  FROM spans
 WHERE kind = 'run' AND ended_at > now() - interval '7 days'
 GROUP BY 1, 2, 3;
