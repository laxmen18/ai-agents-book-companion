SELECT run_id, principal, args_hash, approver, decided_at, outcome
FROM audit
WHERE action = 'issue_refund'
  AND (args ->> 'amount')::numeric > 1000
  AND decided_at >= date_trunc('quarter', now()) - interval '3 months'
ORDER BY decided_at;
