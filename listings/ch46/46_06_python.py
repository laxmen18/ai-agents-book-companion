def reconcile(source, index, dry_run: bool = True) -> Reconciliation:
    src_ids = set(source.list_all_ids())          # may take an hour; that is fine
    idx_ids = set(index.distinct_doc_ids())
    missing = src_ids - idx_ids                   # never ingested, or lost
    orphans = idx_ids - src_ids                   # deleted at source, still served

    if len(orphans) > MAX_SAFE_DELETIONS or len(orphans) > 0.10 * len(idx_ids):
        # A connector outage looks exactly like a mass deletion. Refuse.
        raise SuspiciousReconciliation(len(orphans), len(idx_ids))
    ...
