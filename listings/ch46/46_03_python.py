def sync(state: ConnectorState, source, index, deps) -> ConnectorState:
    if state.phase is Phase.IDLE:
        state.partial = list(source.list_changed(since=overlap(state.watermark)))
        state.phase = Phase.FETCHING
        deps.store.save(state)                  # checkpoint before the expensive part

    while state.partial and deps.budget.remaining():
        doc_id = state.partial[0]
        try:
            ingest_one(source.fetch(doc_id), index, deps)
        except PermanentParseError as e:
            deps.quarantine.put(doc_id, e)      # section 46.3.1, do not retry
        state.partial.pop(0)
        if len(state.partial) % 100 == 0:
            deps.store.save(state)              # bounded rework on a crash
    ...
