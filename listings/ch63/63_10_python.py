def poisoned_doc_blast(doc_id: str, since: datetime, deps) -> Blast:
    queries = deps.retrieval_log.queries_returning(doc_id, since=since)
    runs = {q.run_id for q in queries}
    return Blast(
        queries=len(queries),
        runs=len(runs),
        answers_citing=[r for r in runs if doc_id in deps.traces.citations(r)],
        memories=deps.memory.derived_from(doc_id),
        effects=[e for r in runs for e in deps.ledger.effects(r)
                 if doc_id in e.arg_sources])
