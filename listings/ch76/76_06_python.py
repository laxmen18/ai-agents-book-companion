STAGES = [("shadow", 0.0), ("canary", 0.02), ("staged", 0.10),
          ("staged", 0.25), ("staged", 0.50), ("full", 1.0)]

@dataclass
class Rollout:
    release: str
    previous: str
    stage: int = 0
    entered_at: float = field(default_factory=time.time)
    halted: str | None = None

    def tick(self, guardrails: GuardrailMonitor, gates: GateEvaluator,
             approvals: ApprovalStore, min_dwell_s: float) -> None:
        if self.halted:
            return
        tripped = guardrails.tripped(self.release, since=self.entered_at)
        if tripped:
            self.halted = f"guardrail: {tripped}"
            assign_traffic(self.previous, fraction=1.0)     # revert, seconds
            page_owner(self.release, self.halted)
            return
        if self.stage == len(STAGES) - 1:
            return
        dwelled = time.time() - self.entered_at >= min_dwell_s
        report = gates.evaluate(self.release, self.previous, stage=self.stage)
        if dwelled and report.passed and approvals.approved(self.release, self.stage):
            self.stage += 1
            self.entered_at = time.time()
            assign_traffic(self.release, fraction=STAGES[self.stage][1],
                           sticky_by="user")
