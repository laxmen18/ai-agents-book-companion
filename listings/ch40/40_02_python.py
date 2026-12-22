@dataclass
class GraphState:
    run_id: str
    done: set[str] = field(default_factory=set)
    failed: set[str] = field(default_factory=set)
    skipped: set[str] = field(default_factory=set)
    in_flight: set[str] = field(default_factory=set)
    attempts: dict[str, int] = field(default_factory=dict)   # failures in a row
    artifacts: dict[str, ArtifactRef] = field(default_factory=dict)
    loop_state: dict[str, LoopState] = field(default_factory=dict)
    children: dict[str, str] = field(default_factory=dict)   # node -> child run
    needs_human: dict[str, str] = field(default_factory=dict)  # node -> why
    errors: dict[str, str] = field(default_factory=dict)     # node -> last failure
    keys: dict[str, str] = field(default_factory=dict)       # node -> content key
    rounds: dict[str, int] = field(default_factory=dict)     # node -> times completed
    cost: dict[str, float] = field(default_factory=dict)     # node -> dollars so far
    approved: set[str] = field(default_factory=set)          # a person said: run it
    stopped: str = ""                                        # why the run cannot go on

    def finished(self, g) -> bool:
        settled = self.done | self.failed | self.skipped
        return not self.in_flight and all(
            g.finished(nid, settled) for nid in g.nodes)

    def blocked_reason(self, g) -> str:
        """Why nothing is ready. Four causes, and they need different fixes."""
        waiting = [n for n in g.nodes.values()
                   if n.id not in self.done | self.failed | self.skipped]
        behind = set().union(*(dependents(g, f) for f in self.failed))
        on_human = [n.id for n in waiting if n.id in self.needs_human]
        on_failed = [n.id for n in waiting if n.id in behind]
        unplanned = [n.id for n in waiting
                     if n.kind == "compound" and not g.children(n.id)]
        on_missing = [n.id for n in waiting
                      if any(a not in self.artifacts for a in n.consumes)]
        if on_human:
            return f"waiting for a person: {sorted(on_human)[:5]}"
        if on_failed:
            return f"blocked on failed nodes: {sorted(on_failed)[:5]}"
        if unplanned:
            return f"compound nodes nobody decomposed: {sorted(unplanned)[:5]}"
        if on_missing:
            return f"blocked on missing artifacts for: {sorted(on_missing)[:5]}"
        return f"cycle with no ready entry point among {sorted(n.id for n in waiting)[:5]}"
