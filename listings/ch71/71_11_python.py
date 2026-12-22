def fork(store, run_id: str, step: int, patch: Callable[[RunContext], RunContext],
         world: SimulatedWorld, n: int = 10) -> list[ForkResult]:
    base = state_at(store, run_id, step - 1)
    results = []
    for seed in range(n):
        ctx = patch(base.clone())
        ctx = ctx.bind_tools(world.from_effects(ctx.state.effects, seed=seed))
        results.append(run_forward(ctx, max_steps=5, seed=seed))
    return results
