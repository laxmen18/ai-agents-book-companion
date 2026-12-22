def capture_decision(run: RunSummary, tenant: TenantPolicy) -> Capture:
    if tenant.capture == "never":
        return Capture.NONE
    if run.outcome in ("failure", "escalated") or run.flags:
        return Capture.FULL                # keep everything for failures
    if run.guardrail_events or run.policy_denials:
        return Capture.FULL
    if run.cost_usd > tenant.p99_cost or run.steps > tenant.p99_steps:
        return Capture.FULL                # the expensive tail
    if stable_hash(run.run_id) % 100 < tenant.success_sample_pct:
        return Capture.FULL
    return Capture.CONTEXT_IDS_ONLY        # the context span, always
