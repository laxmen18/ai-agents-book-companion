def load(store, run_id: str) -> RunState:
    raw, from_seq = store.latest_snapshot(run_id)       # (None, 0) if there is none
    state = migrate(raw) if raw else RunState.empty(run_id)     # section 39.6
    for event in store.events_since(run_id, from_seq):
        state = apply_event(state, event)               # the live path's reducer
    state.effects = store.effects(run_id)               # the ledger is a table
    return state


def maybe_snapshot(store, state: RunState, every: int = 25) -> None:
    if state.seq - state.snapshot_seq >= every:
        store.put_snapshot(state)                       # disposable by design
