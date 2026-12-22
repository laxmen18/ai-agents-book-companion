@dataclass(frozen=True)
class ToolSpec:
    name: str                          # "runbooks.execute_step"; namespaced (§22.4)
    version: str                       # semantic: "2.3.0"
    description: str                   # a prompt (§21.2); reviewed like one
    input_schema: dict
    output_schema: dict
    effect: Effect                     # §20.3: read | write | destructive; plus
                                       #        the resources it declares (§41.2.1)
    permissions: frozenset[str]        # what a capability must hold to see it
    cost: CostModel                    # per call, for budgets (§98.4)
    max_duration_s: int
    cancellable: bool                  # §98.5.1
    compensation: str | None           # tool name that undoes it, if any
    sandbox: SandboxProfile            # §99.3: light | heavy; resource limits
    egress: frozenset[str]             # hosts it may reach, via the proxy
    credentials: tuple[CredentialNeed, ...]   # what the broker must grant (§101.2)
    idempotency: Literal["natural", "keyed", "none"]   # §24.3
    owner: str                         # team accountable for it
    status: Literal["dev", "review", "active", "deprecated", "retired"]
    image: str                         # sandbox image digest, pinned
    review: ReviewRecord | None        # who approved promotion, when, against what
