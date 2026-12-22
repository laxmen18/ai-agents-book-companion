@dataclass
class RunState:
    """DURABLE. Everything here is written to the store. Nothing here is
    derivable, and nothing here holds a connection."""
    schema_version: int                         # section 39.6
    run_id: str
    task_id: str
    session_id: str | None
    principal: str

    status: RunStatus                           # section 38.4: the scheduler's view
    machine: S                                  # section 18.2.3: the agent's view
    step: int
    seq: int                                    # last applied event sequence

    goal: str
    plan: TaskGraph | None                      # section 32.3
    artifacts: dict[str, ArtifactRef]           # name -> pointer, not content
    effects: list[EffectRecord]                 # section 24.4.1; LOAD-BEARING
    pinned: PinnedFacts                         # section 27.3.2

    budget_spent: Spend
    resume: Resume | None                       # what it is waiting on
    reclaims: int = 0

    # Carried over from section 18.2.3's machine state, unchanged in meaning.
    pending_calls: list[ToolCall] = field(default_factory=list)
    seen_calls: dict[str, int] = field(default_factory=dict)
    repeats: int = 0
    answer: str | None = None
    note: str | None = None
    started_at: float = 0.0
    suspended_at: float | None = None           # section 39.9 reads this
    snapshot_seq: int = 0                       # section 39.3.2


@dataclass
class RunContext:
    """EPHEMERAL. Rebuilt on every resume. Nothing here is written."""
    state: RunState
    messages: list[Message]                     # rebuilt from events
    assembled: AssembledContext | None          # section 30.9
    capability: Capability                      # RE-MINTED, not restored
    lease: Lease                                # this worker's claim (38.4)
    tools: ToolPlane
    gateway: ModelGateway
    policy: PolicyEngine
    trace: Trace
