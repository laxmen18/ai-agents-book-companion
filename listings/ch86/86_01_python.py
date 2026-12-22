class WorkflowRuns(Protocol):
    def get(self, run_id: str) -> WorkflowRun | None: ...
    def create(self, run_id: str, *, workflow: str, key: str) -> RunHandle: ...
    def resume(self, run_id: str) -> RunHandle: ...        # from its last checkpoint
    def last_success(self, workflow: str) -> WorkflowRun | None: ...

def start_or_attach(workflow: str, logical_key: str, store: WorkflowRuns) -> RunHandle:
    run_id = f"{workflow}:{logical_key}"
    existing = store.get(run_id)
    if existing is None:
        return store.create(run_id, workflow=workflow, key=logical_key)
    if existing.status in ("succeeded", "succeeded_with_exceptions"):
        return existing.handle(readonly=True)          # nothing to do
    if existing.status in ("running", "suspended"):
        return existing.handle()                       # attach; do not start a second
    return store.resume(run_id)                        # failed: resume from checkpoint
