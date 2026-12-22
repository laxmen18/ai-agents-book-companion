def worker_loop(cfg: WorkerConfig, deps: WorkerDeps) -> None:
    store = deps.store
    while not deps.shutdown.is_set():
        run_id = store.claim_next(cfg.worker_id, cfg.lease_s, classes=cfg.classes,
                                  at_cap=deps.tenants.at_cap)       # 42.2, 42.3
        if run_id is None:
            deps.shutdown.wait(cfg.idle_poll_s)                     # not a busy loop
            continue
        try:
            if store.row(run_id)["reclaims"] >= cfg.max_reclaims:   # 42.2.1
                dead_letter(store, run_id, DLQReason.POISON,
                            f"reclaimed {cfg.max_reclaims} times")
                continue
            with Heartbeat(store, run_id, cfg.worker_id, cfg.lease_s):
                run_claimed(run_id, cfg, deps)
        except (LeaseLost, ConcurrentModification):
            deps.metrics.inc("lease_lost")                  # another worker owns it
        except Cancelled as stop:                           # section 41.4.2
            store.cancel_run(load(store, run_id), Lease(run_id, cfg.worker_id, 0.0), str(stop))
        except Exception as e:
            fail_or_dlq(store, run_id, e)                   # section 42.3.3
        finally:
            store.release_lease(run_id, cfg.worker_id)      # never hold on exit
