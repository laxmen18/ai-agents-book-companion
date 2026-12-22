WITH per_user AS (
    SELECT tenant, user_id, SUM(cost_usd) AS spend, COUNT(DISTINCT run_id) AS runs
    FROM usage_priced
    WHERE at >= date_trunc('month', now()) AND origin = 'interactive'
    GROUP BY 1, 2
), ranked AS (
    SELECT *, SUM(spend) OVER (ORDER BY spend DESC) / SUM(spend) OVER () AS cum_share,
           ROW_NUMBER() OVER (ORDER BY spend DESC)::float / COUNT(*) OVER () AS user_pct
    FROM per_user
)
SELECT MIN(user_pct) FILTER (WHERE cum_share >= 0.5) AS users_for_half_of_spend,
       MAX(spend) AS top_user_spend,
       PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY spend) AS median_user_spend
FROM ranked;
