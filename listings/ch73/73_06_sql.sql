SELECT a.name AS first, b.name AS then, COUNT(*) AS pairs,
       COUNT(*)::float / (SELECT COUNT(DISTINCT run_id) FROM agent_spans
                          WHERE kind = 'tool' AND name = a.name) AS rate
FROM agent_spans a
JOIN agent_spans b ON b.run_id = a.run_id AND b.kind = 'tool'
                  AND b.step = a.step + 1
WHERE a.kind = 'tool' AND a.started_at > now() - interval '7 days'
GROUP BY 1, 2 HAVING COUNT(*) > 100
ORDER BY rate DESC LIMIT 20;
