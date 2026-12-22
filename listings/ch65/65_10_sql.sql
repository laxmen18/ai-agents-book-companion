SELECT a.run_id, a.action, a.rule_id
FROM audit a
JOIN policy_rules r ON r.rule_id = a.rule_id AND r.version = a.policy_version
WHERE r.decision = 'approve'
  AND a.executed_at IS NOT NULL
  AND a.approver IS NULL;          -- should always return zero rows
