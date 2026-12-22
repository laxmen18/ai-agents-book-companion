def step_and_emit(rs: RunState, event: Event,
                  ctx: RunContext) -> tuple[RunState, list[Event]]:
    """Decide with section 18.2.3's step(), record what changed, and build
    the new state from the record alone."""
    scratch = copy.deepcopy(rs)
    step(MachineView(scratch, ctx.messages), event, ctx)     # the same function
    _account_output(scratch, event)                          # step() counts input only
    _settle_status(scratch, event.at)                        # section 38.4's status

    emitted = _records(event, *_changes(rs, scratch), seq=rs.seq)
    new_state = rs
    for e in emitted:
        new_state = apply_event(new_state, e)
    return new_state, emitted


def apply_event(state: RunState, event: Event) -> RunState:
    """The reducer. Live execution and replay both come through here, and
    it consults nothing but the event."""
    new = copy.copy(state)
    for name, value in event.payload.get("set", {}).items():
        setattr(new, name, copy.deepcopy(value))
    for name, added in event.payload.get("merge", {}).items():
        setattr(new, name, {**getattr(new, name), **added})
    new.seq = event.seq
    return new
