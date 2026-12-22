SELECT date_trunc('day', r.ended_at) AS day, r.product, r.config_id,
       sum(u.cost_usd) / nullif(count(DISTINCT r.run_id)
                                FILTER (WHERE r.outcome = 'answered'), 0)
         AS cost_per_success
  FROM spans r
  JOIN usage u ON u.run_id = r.run_id
 WHERE r.kind = 'run' AND r.ended_at > now() - interval '30 days'
 GROUP BY 1, 2, 3;
