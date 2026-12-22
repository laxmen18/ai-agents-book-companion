def translate_checkpoint(old: dict, mapping: StateMapping) -> RunState:
    # Read the framework's serialised state and build this book's RunState.
    # Only durable fields are carried; ephemeral ones are rebuilt on resume
    # (section 39.2).
    msgs = mapping.messages(old)                      # framework message objects -> events
    effects = mapping.effects(old)                    # must be complete, or refuse
    if effects is None:
        raise Untranslatable("cannot establish which effects already happened")
    return RunState(
        schema_version=CURRENT_SCHEMA_VERSION,
        run_id=mapping.run_id(old), task_id=mapping.task_id(old),
        session_id=None, principal=mapping.principal(old),
        status=mapping.status(old), machine=mapping.machine_state(old),
        step=mapping.step(old), seq=0,
        goal=mapping.goal(old), plan=mapping.plan(old),
        artifacts=mapping.artifacts(old), effects=effects,
        pinned=mapping.pinned(old), budget_spent=mapping.spend(old),
        resume=mapping.resume_condition(old))
