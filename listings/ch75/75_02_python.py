@dataclass(frozen=True)
class Steer:
    kind: Literal["pause", "resume", "constrain", "correct", "redirect", "stop"]
    text: str
    from_user: str
    at: float
    plan_node: str | None = None     # when the user acted on a specific plan step

async def apply_steering(ctx: RunContext, inbox: SteeringInbox, deps) -> str | None:
    """Runs at a step boundary. Returns the status the run moves to, or None
    to carry on with the next step."""
    for msg in inbox.drain(ctx.state.run_id):
        deps.store.append_event(ctx.state.run_id, Event("steer", asdict(msg)))
        match msg.kind:
            case "pause":
                return "suspended"          # section 39.9; a "resume" message wakes it
            case "stop":
                return "stopped_by_user"    # the loop still writes the summary
            case "constrain":
                ctx.state.pinned.add_constraint(msg.text, source=msg.from_user)
            case "correct":
                ctx.state.pinned.add_note(f"User correction: {msg.text}")
            case "redirect":
                ctx.state.plan = await deps.planner.replan(ctx, instruction=msg.text)
    return None
