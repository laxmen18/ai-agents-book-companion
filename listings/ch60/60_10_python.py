async def recover_worker(sub: SubtaskSpec, dead: WorkerRef,
                         ctx: RunContext, deps) -> WorkerResult:
    effects = deps.ledger.for_worker(dead.id)
    committed = [e for e in effects if e.status is EffectStatus.DONE]
    ambiguous = [e for e in effects if e.status is EffectStatus.INTENT]

    if ambiguous:
        return WorkerResult.needs_human(                  # section 39.4
            f"worker {dead.id} died with {len(ambiguous)} effects in an "
            f"unknown state: {[e.name for e in ambiguous]}")

    if committed and not all(e.idempotent for e in committed):
        # Reshape the task so the replacement does not redo them.
        sub = sub.excluding(completed=[e.name for e in committed])

    if (ck := deps.store.last_checkpoint(dead.id)) is not None:
        return await deps.workers.resume(sub, from_checkpoint=ck)   # cheapest
    return await deps.workers.dispatch(sub.with_attempt(dead.attempt + 1))
