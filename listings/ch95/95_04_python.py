@dataclass
class ApproverStats:
    approver: str
    period: str
    n: int
    approve_rate: float
    median_seconds: float            # time from shown to decided
    opened_details_rate: float       # expanded the diff, trace, or evidence
    canary_catch_rate: float | None  # planted bad requests rejected, if any shown

def approval_health(s: ApproverStats, baseline: ApproverStats, p: Policy) -> list[str]:
    issues = []
    if s.approve_rate > p.max_approve_rate and s.median_seconds < p.min_seconds:
        issues.append("near-universal approval at reading-impossible speed")
    if s.opened_details_rate < baseline.opened_details_rate * 0.5:
        issues.append("details opened half as often as at baseline")
    if s.canary_catch_rate is not None and s.canary_catch_rate < p.min_canary_catch:
        issues.append(f"caught {s.canary_catch_rate:.0%} of planted bad requests")
    return issues
