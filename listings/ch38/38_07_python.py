def worker(deps: Deps, worker_id: str) -> None:
    while not shutting_down():
        run = deps.store.claim_next(worker_id, ttl_s=30)
        if run is None:
            sleep(poll_interval_with_jitter())
            continue
        try:
            while run.status is RunStatus.RUNNING:
                run = deps.kernel.advance(run, deps)     # exactly one transition
                deps.store.checkpoint(run, run.lease)
                run.lease = deps.store.renew(run.lease, ttl_s=30)
                if deps.scheduler.should_yield(run):     # fairness, section 40.4
                    deps.store.transition(run.id, RunStatus.SUSPENDED,
                                          reason="yielded")
        except Exception as exc:
            deps.store.transition(run.id, RunStatus.FAILED, reason=repr(exc))
