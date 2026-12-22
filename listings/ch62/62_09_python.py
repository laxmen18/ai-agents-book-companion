def investigate_source(source_id: str, since: datetime, deps) -> Investigation:
    runs = deps.traces.runs_that_read(source_id, since=since)
    effects = [e for r in runs for e in deps.ledger.effects(r.run_id)]
    return Investigation(
        runs=len(runs),
        effects_after_read=[e for e in effects if e.after(r.read_at(source_id))],
        tainted=[e for e in effects if source_id in e.arg_sources],
        users=sorted({r.principal for r in runs}))
