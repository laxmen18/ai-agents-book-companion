@dataclass
class GraphState:
    ...

    def apply(self, node_id: str, outcome: Outcome) -> None:
        """One attempt at a node is over. The only place these sets change
        in the ordinary course of a run."""
        self.in_flight.discard(node_id)
        self.children.pop(node_id, None)
        self.cost[node_id] = self.cost.get(node_id, 0.0) + outcome.cost_usd
        if outcome.failed:
            self.attempts[node_id] = self.attempts.get(node_id, 0) + 1
            self.failed.add(node_id)
            self.errors[node_id] = outcome.error
            return
        self.attempts.pop(node_id, None)
        self.failed.discard(node_id)
        self.errors.pop(node_id, None)
        self.artifacts.update(outcome.artifacts)
        self.rounds[node_id] = self.rounds.get(node_id, 0) + 1
        self.done.add(node_id)

    def reset_to_ready(self, node_id: str) -> None:
        """Retry in place: same id, so nothing that refers to it changes."""
        self.in_flight.discard(node_id)
        self.failed.discard(node_id)
        self.done.discard(node_id)

    def skip_dependents(self, g, node_id: str) -> list[str]:
        """Everything that can no longer run because `node_id` failed for
        good. Skipped, not failed: the failure is one node's."""
        dead = sorted(dependents(g, node_id) - self.done - self.failed - self.in_flight)
        self.skipped.update(dead)
        return dead

    def mark_needs_human(self, node_id: str, why: str) -> None:
        """Out of flight, and not offered again until a person says what
        it did."""
        self.in_flight.discard(node_id)
        self.needs_human[node_id] = why

    @property
    def spent_usd(self) -> float:
        return sum(self.cost.values())
