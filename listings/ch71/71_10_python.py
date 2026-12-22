class RunHistory(Protocol):                 # the read side of chapter 39's store
    def snapshot_at_or_before(self, run_id: str, step: int) -> Snapshot: ...
    def events(self, run_id: str, *, after_seq: int) -> Iterator[Event]: ...

def state_at(store: RunHistory, run_id: str, step: int) -> RunContext:
    snap = store.snapshot_at_or_before(run_id, step)
    state = RunState.from_json(migrate(snap.state))          # section 39.6
    for ev in store.events(run_id, after_seq=snap.seq):
        if ev.step > step:
            break
        state = apply_event(state, ev)
    return rehydrate(state, mode="forensic")                 # read-only tools
