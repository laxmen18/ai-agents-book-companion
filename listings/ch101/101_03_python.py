@dataclass(frozen=True)
class ApprovalRequest:
    approval_id: str
    run_id: str
    product: str
    principal: str
    calls: tuple[ToolCall, ...]        # the exact calls; a wave may need several
    calls_hash: str                    # binds the decision to these calls
    route: str                         # "oncall:checkout-api"
    rule_id: str
    bundle_version: str
    summary: str                       # what and why, written for the approver (§65.2)
    evidence_refs: tuple[str, ...]     # trace spans and artefacts shown
    unusual: tuple[str, ...]           # §65.2's unusual-flags
    expires_at: datetime
    escalation: tuple[str, ...]        # routes to try, in order, on expiry
    canary: bool = False               # §95.5.1: a planted test request
