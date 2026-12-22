SELECT name, attributes->>'tool_version' AS ver,
       AVG((status = 'error')::int) FILTER (WHERE started_at > now() - interval '1 day') AS err_1d,
       AVG((status = 'error')::int) FILTER (WHERE started_at <= now() - interval '1 day'
                                              AND started_at > now() - interval '8 days') AS err_7d,
       COUNT(*) FILTER (WHERE started_at > now() - interval '1 day') AS n_1d
FROM agent_spans
WHERE kind = 'tool' AND started_at > now() - interval '8 days'
GROUP BY 1, 2
HAVING COUNT(*) FILTER (WHERE started_at > now() - interval '1 day') > 50
ORDER BY err_1d - err_7d DESC NULLS LAST;
