@dataclass(frozen=True)
class AuditRecord:
    run_id: str
    principal: str                  # on whose behalf
    action: str
    args_hash: str                  # exactly what ran
    decision: Literal["allow", "allow_and_record", "approved", "denied"]
    rule_id: str | None             # the policy rule that decided, if any
    policy_version: int
    approver: str | None            # the human, if one decided
    evidence_refs: list[str]        # what the approver was shown
    decided_at: datetime
    executed_at: datetime | None
    outcome: str | None             # from the effect ledger
    prev_hash: str                  # chain, see below
