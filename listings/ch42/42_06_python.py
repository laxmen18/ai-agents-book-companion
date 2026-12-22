@dataclass
class DeadLetter:
    run_id: str
    reason: DLQReason        # UNPARSEABLE | POISON | RUNTIME_ERROR
    detail: str              # human-readable, first thing anyone reads
    state_snapshot_uri: str  # the exact state that broke it
    attempts: int
    replayable: bool         # can this be re-enqueued after a code fix?
