def resume(store, run_id: str, worker_id: str, deps: Deps) -> RunContext:
    state = load(store, run_id)                          # sections 39.3.2, 39.6
    lease = store.lease_for(run_id, worker_id)           # LeaseLost if not ours

    # Everything below this line is REBUILT, not restored.
    messages = rebuild_messages(store.events(run_id), state)
    capability = deps.policy.mint(state.principal, state.run_id,
                                  ttl_s=LEASE_TTL)       # re-minted
    ctx = RunContext(state=state, messages=messages, assembled=None,
                     capability=capability, lease=lease, tools=deps.tools,
                     gateway=deps.gateway, policy=deps.policy,
                     trace=Trace(run_id=run_id))

    # Then reconcile with a world that has moved. Sections below.
    reconcile_effects(ctx, store)
    reconcile_world(ctx, deps)
    return ctx
