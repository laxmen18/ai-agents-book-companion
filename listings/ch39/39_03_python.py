@dataclass
class EffectRecord:
    run_id: str
    step: int
    tool: str
    fingerprint: str                     # section 11.6.2
    idempotency_key: str                 # stored, never recomputed (39.8)
    effect_class: str
    at: float
    status: str = "intent"               # intent | ok | failed | unknown
    finished_at: float | None = None
    result_sha256: str | None = None     # the observation, by reference
    compensation: str | None = None
    summary: str = ""

    def as_row(self) -> tuple:
        return (self.run_id, self.idempotency_key, self.step, self.tool,
                self.effect_class, self.status, self.fingerprint, self.at,
                self.finished_at, self.result_sha256)
