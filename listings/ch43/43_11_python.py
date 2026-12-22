def recover(run_id: str, store) -> RunState:
    events, unreadable = readable_events(store, run_id)       # the durable truth
    ledger = store.effects(run_id)                            # a table of its own
    if _recovered_and_failed_again(events):
        raise Unrecoverable(f"{run_id}: recovered once already, and it did not help")
    for cutoff in range(len(events), 0, -1):
        try:
            candidate = fold(run_id, events[:cutoff])         # section 39.3.2
        except Exception:
            continue
        candidate.effects = [e for e in ledger if e.step <= candidate.step]
        if not check_invariants(candidate):
            set_aside = events[cutoff:], unreadable, [e for e in ledger if e.step > candidate.step]
            return _adopt(store, candidate, *set_aside)
    raise Unrecoverable(f"{run_id}: no prefix of its log is a state the runtime could have "
                        f"produced")                          # section 42.3.3's DLQ
