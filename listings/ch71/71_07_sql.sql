SELECT run_id, name, attributes->>'args_hash' AS args, COUNT(*) AS n
FROM agent_spans
WHERE kind = 'tool' AND started_at > now() - interval '1 day'
GROUP BY 1, 2, 3 HAVING COUNT(*) >= 3
ORDER BY n DESC LIMIT 50;
