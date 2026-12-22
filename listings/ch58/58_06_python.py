@dataclass(frozen=True)
class Stage:
    name: str
    agent: type[Agent]
    requires: type[BaseModel]
    produces: type[BaseModel]
    invariants: list[Callable[[BaseModel], bool]]   # checked after the stage
    budget: Budget
    retries: int = 1

def run_stage(s: Stage, artifact, ctx, deps):
    assert isinstance(artifact, s.requires)
    out = s.agent.run(artifact, ctx=ctx.child(s.name), budget=s.budget)
    out = s.produces.model_validate(out)
    failed = [inv for inv in s.invariants if not inv(out)]
    if failed:
        raise InvariantViolation(s.name, [i.__name__ for i in failed])
    return out
