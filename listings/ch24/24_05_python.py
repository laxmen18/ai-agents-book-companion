@dataclass(frozen=True)
class EffectRecord:
    run_id: str
    step: int
    tool: str
    fingerprint: str            # section 11.6.2's call fingerprint
    idempotency_key: str
    effect_class: str
    compensation: str | None    # the tool that undoes it, if any
    summary: str                # one human-readable line
    at: float
