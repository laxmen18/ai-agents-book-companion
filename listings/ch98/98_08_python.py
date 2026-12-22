async def worker_loop(cfg: WorkerConfig, kernel: Kernel, deps: Deps) -> None:
    while not deps.shutdown.is_set():
        if await deps.killswitch.platform_halted():
            await deps.shutdown.wait_for(cfg.halted_poll_s)
            continue
        claim = await deps.store.claim(worker_id=cfg.worker_id,
                                       classes=deps.scheduler.eligible_classes(),
                                       exclude_products=await deps.killswitch.halted(),
                                       lease_s=cfg.lease_s)
        if claim is None:
            await deps.shutdown.wait_for(cfg.idle_poll_s)
            continue
        try:
            ctx = await rebuild_context(claim, kernel, deps)         # §39.2, re-mint
            for _ in range(deps.scheduler.max_steps(claim.cls)):     # §98.3.3
                ctx = await kernel.advance(ctx)
                if ctx.state.machine in TERMINAL or ctx.state.machine in SUSPENDED:
                    break
            else:
                await deps.store.yield_run(claim, not_before=0)      # fairness
        except (LeaseLost, ConcurrentModification):                  # fenced: §42.2
            deps.metrics.inc("lease_lost", cls=claim.cls)
        except Exception as e:
            await deps.store.fail_or_dlq(claim, e)                   # §42.3.3; repair first
        finally:
            await deps.store.release(claim)
