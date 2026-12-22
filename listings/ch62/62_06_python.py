@dataclass(frozen=True)
class Tainted(Generic[T]):
    value: T
    sources: frozenset[SourceRef]

    @property
    def untrusted(self) -> bool:
        return any(s.trust in (Trust.NONE, Trust.LOW) for s in self.sources)

def check_call(call: ToolCall, policy: Policy) -> Decision:
    tainted_args = [a for a in call.arguments.values()
                    if isinstance(a, Tainted) and a.untrusted]
    if tainted_args and policy.effect_of(call.name) is not Effect.READ:
        return Decision.require_approval(
            f"{call.name} arguments derive from untrusted content: "
            f"{[s.label for a in tainted_args for s in a.sources]}")
    return Decision.allow()
