async def worker_loop(cfg: WorkerConfig, deps: Deps) -> None:
    while not deps.shutdown.is_set():
        claim = await deps.store.claim(worker_id=cfg.worker_id,
                                       classes=cfg.classes,
                                       lease_s=cfg.lease_s)
        if claim is None:
            await deps.shutdown.wait_for(cfg.idle_poll_s)   # not a busy loop
            continue

        ctx = rebuild_context(claim.state, deps)            # section 39.2
        try:
            for _ in range(cfg.max_steps_per_claim):        # section 40.4
                if not await deps.limiter.reserve_for(ctx):
                    await deps.store.yield_run(claim, not_before=backoff(ctx))
                    break                                   # section 42.5
                outcome = await execute_step(ctx, ctx.next_calls(), ctx.scope)
                await deps.store.commit_step(claim.run_id, claim.epoch, outcome)
                if ctx.state.status.is_terminal():
                    break
            else:
                await deps.store.yield_run(claim, not_before=0)   # fairness
        except LeaseLost:
            deps.metrics.inc("lease_lost")                  # another worker owns it
        except Exception as e:
            await deps.store.fail_or_dlq(claim, e)          # section 42.3.3
        finally:
            await deps.store.release(claim)                 # never hold on exit
