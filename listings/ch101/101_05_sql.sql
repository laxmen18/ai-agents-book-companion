-- 1. Every effectful action taken by Pager against a service last quarter,
--    with who approved it and under which rule.
SELECT a.decided_at, a.run_id, a.action, a.args_hash, a.decision,
       a.rule_id, a.bundle_version, a.approver, e.outcome
  FROM audit a
  LEFT JOIN effects e ON e.idem_key = a.idem_key
 WHERE a.product = 'pager'
   AND a.effect_class <> 'read'
   AND a.target_service = 'checkout-api'
   AND a.decided_at >= date '2026-07-01' AND a.decided_at < date '2026-10-01'
 ORDER BY a.decided_at;

-- 2. Did any run act for a principal after that principal lost a permission
--    the action required? (Should return no rows.)
SELECT a.run_id, a.principal, a.action, a.decided_at, r.revoked_at
  FROM audit a
  JOIN permission_revocations r
    ON r.principal = a.principal AND r.permission = ANY (a.required_permissions)
 WHERE a.decided_at > r.revoked_at
   AND a.decision IN ('allow', 'allow_and_record', 'approved');

-- 3. Approvals decided faster than a person could read them, by approver.
SELECT approver, count(*) AS n,
       percentile_cont(0.5) WITHIN GROUP (ORDER BY decide_seconds) AS median_s,
       avg((decide_seconds < 5)::int) AS share_under_5s
  FROM approvals
 WHERE decided_at >= now() - interval '30 days' AND NOT canary
 GROUP BY approver
HAVING count(*) >= 20
 ORDER BY share_under_5s DESC;
