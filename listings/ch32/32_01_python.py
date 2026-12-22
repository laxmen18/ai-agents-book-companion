"""taskgraph.py: the plan representation used from here to Chapter 40."""

@dataclass
class Node:
    id: str
    parent: str | None                   # None for the root
    kind: Literal["compound", "primitive"]
    goal: str                            # one sentence, in the task's terms

    # Primitive nodes only: what to actually do.
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)

    # The contract with the rest of the graph.
    depends_on: list[str] = field(default_factory=list)
    produces: list[Artifact] = field(default_factory=list)
    consumes: list[str] = field(default_factory=list)   # artifact names

    # The part that makes section 32.1's arithmetic work.
    done_when: "Criterion" = field(default_factory=lambda: Criterion.model_says())

    est_steps: int = 1
    est_cost_usd: float = 0.0
    max_attempts: int = 3


@dataclass(frozen=True)
class Artifact:
    name: str                            # 'converted_rows', 'patch', 'report'
    kind: str                            # 'file' | 'value' | 'record' | 'none'
    schema: dict | None = None           # validated on production


@dataclass(frozen=True)
class Criterion:
    """How we know a node is done. Ordered by how much we should trust it."""
    kind: Literal["assertion", "tool_check", "artifact_valid", "model_says"]
    expr: str | None = None              # for assertion / tool_check

    @staticmethod
    def model_says() -> "Criterion":
        return Criterion(kind="model_says")
