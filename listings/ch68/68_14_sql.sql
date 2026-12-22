WITH per_task AS (
    SELECT r.task_id, r.config_id,
           AVG(CASE WHEN s.passed THEN 1.0 ELSE 0.0 END) AS pass_rate,
           COUNT(*) AS n
    FROM eval_run r
    JOIN eval_score s ON s.run_id = r.run_id
     AND s.scorer = :primary AND s.scorer_version = :scorer_version
    WHERE r.batch_id IN (:baseline_batch, :candidate_batch)
      AND r.status IN ('completed', 'agent_error', 'timeout')
    GROUP BY r.task_id, r.config_id
)
SELECT b.task_id,
       b.pass_rate AS baseline, c.pass_rate AS candidate,
       c.pass_rate - b.pass_rate AS delta, b.n AS n_base, c.n AS n_cand
FROM per_task b
JOIN per_task c ON c.task_id = b.task_id
WHERE b.config_id = :baseline_config AND c.config_id = :candidate_config
ORDER BY ABS(c.pass_rate - b.pass_rate) DESC, b.task_id;
