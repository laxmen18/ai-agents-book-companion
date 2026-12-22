def resume(store, run_id: str, worker_id: str, deps: Deps) -> RunContext:
    state = load(store, run_id)                          # section 39.3.2
    state = migrate(state)                               # section 39.6

    # Everything below this line is REBUILT, not restored.
    messages = rebuild_messages(store.events(run_id), state)
    capability = deps.policy.mint(state.principal, state.run_id,
                                  ttl_s=LEASE_TTL)       # re-minted
    ctx = RunContext(state=state, messages=messages, assembled=None,
                     capability=capability, tools=deps.tools,
                     gateway=deps.gateway, trace=Trace(run_id=run_id))

    # Then reconcile with a world that has moved. Sections below.
    reconcile_effects(ctx, store)
    reconcile_world(ctx, deps)
    return ctx
