class AgentEnvironment(Protocol):
    def reset(self, task_id: str, seed: int) -> Observation:
        """Fresh, isolated world state for one task. Same (task_id, seed) -> same world."""
    def tools(self) -> list[ToolSpec]:
        """What the agent may call. The grader is never among them."""
    def step(self, call: ToolCall) -> StepResult:
        """Execute one call against the world; return observation and an effect record."""
    def snapshot(self) -> SnapshotId: ...
    def restore(self, snap: SnapshotId) -> None: ...
    def grade(self) -> Grade:
        """Inspect the final world state. Runs outside the agent's reach (§91.4)."""
    def close(self) -> None: ...

@dataclass
class StepResult:
    observation: str | dict
    effects: list[Effect]          # what changed in the world, for the trace and the grader
    cost: StepCost                 # simulated latency, tokens, money
    terminated: bool               # the task reached an end state
    truncated: bool                # a budget or step limit ended it
