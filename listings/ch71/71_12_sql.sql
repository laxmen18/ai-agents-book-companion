SELECT c.prompt_ver, c.model, c.tools_ver, c.policy_ver,
       COUNT(*) AS runs,
       AVG((r.outcome = 'success')::int) AS success,
       MIN(r.started_at) AS first_seen
FROM agent_runs r JOIN agent_configs c USING (config_id)
WHERE r.started_at > now() - interval '14 days' AND r.task_kind = :kind
GROUP BY 1, 2, 3, 4
ORDER BY first_seen;
