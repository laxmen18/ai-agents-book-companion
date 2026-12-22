def platform_canary_tick(release: str, workers: WorkerFleet, metrics: Metrics,
                         products: list[str], stage: int) -> CanaryDecision:
    canary = workers.running(release)
    control = workers.running(workers.current_release)
    for product in products:
        for g in GUARDRAILS[product]:                     # §102.6, per product
            c = metrics.window(g, product=product, workers=canary)
            b = metrics.window(g, product=product, workers=control)
            if g.breached(c, b):                          # relative threshold + interval
                return CanaryDecision.rollback(f"{product}: {g.name}")
    if metrics.overhead_p95(workers=canary) > OVERHEAD_BUDGET_MS:   # §96.4.2
        return CanaryDecision.rollback("platform overhead over budget")
    if stage_dwell_elapsed(release, stage):
        return CanaryDecision.advance(next_fraction(stage))
    return CanaryDecision.hold()
