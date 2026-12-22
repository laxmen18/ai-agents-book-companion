def rescore(store: ResultStore, blobs: BlobStore, scorer: Scorer,
            tasks: dict[str, EvalTask], batch_ids: list[str]) -> RescoreReport:
    changed = 0
    for batch_id in batch_ids:
        runs = [r for r in store.final_runs(batch_id) if r["status"] == "completed"]
        before = store.scores_for([r["run_id"] for r in runs],
                                  versions={scorer.name: scorer.version - 1})
        for run in runs:
            task = tasks[run["task_id"]]
            if scorer.name not in task.check_names:
                continue
            snap = blobs.snapshot(run["snapshot_uri"])
            new = scorer.score(task, snap, blobs.trace(run["trace_uri"]))
            old = next((s for s in before[run["run_id"]] if s.scorer == scorer.name), None)
            store.put_score(run["run_id"], new)     # adds a row; never overwrites
            changed += old is not None and old.passed != new.passed
    return RescoreReport(scorer=scorer.name, version=scorer.version, flips=changed)
