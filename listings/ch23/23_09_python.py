@dataclass
class AuditRecord:
    record_id: str
    run_id: str
    principal_id: str
    on_behalf_of: str | None        # the confused-deputy field
    tool: str
    arguments_digest: str           # sha256; arguments may contain anything
    arguments: dict | None          # full, only for destructive tools
    effect_class: str
    capability_digest: str          # what authority was used
    started_at: float
    # written by the second call:
    status: str | None = None       # ok | rejected | denied | error | timeout
    finished_at: float | None = None
    result_bytes: int | None = None
    detail: str | None = None
