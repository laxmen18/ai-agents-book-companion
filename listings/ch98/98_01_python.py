@dataclass(frozen=True)
class SubtaskLimits:
    max_fanout: int = 4
    budget_fraction: float = 0.5         # of what the parent has left
    agent: str | None = None             # None: the parent's own agent


@dataclass(frozen=True)
class AgentConfig:                       # §96.7.1's file, parsed
    agent: str
    release: str
    tools: tuple[str, ...]               # "runbooks.execute_step@2": pinned
    budgets: BudgetLimits                # the run's limits and the product's daily one
    subtasks: SubtaskLimits
    on_exhausted: Literal["suspend", "answer", "summarise"]    # §72.6
    revalidate_after: float | None       # seconds suspended before §98.5.2's check

    def tool_version(self, name: str) -> str: ...


@dataclass
class RunState:                          # §39.2's durable half: every field
    # it declared, and five more.
    agent: str = ""                      # whose AgentConfig drives this run
    parent_id: str | None = None         # set on a sub-task (§98.3.2)
    depth: int = 0
    assembler_version: str = ""          # pinned when the run starts (§100.5)
    trace_id: str = ""                   # one trace across every worker (§102.1)


@dataclass
class RunContext:                        # §39.2's ephemeral half, on the platform
    state: RunState
    config: AgentConfig
    messages: list[Message]              # rebuilt from events, as before
    capability: Capability               # re-minted on every resume, as before
    lease: Lease
    call_ctx: CallContext                # §96.5.1: goes with every call to a plane
    policy_state: PolicyState            # what the policy engine knows of this run (§101.3)
    budget: RunBudget                    # this run's place in the stack (§98.4)
    scope: CancelScope                   # §41.4
    tools: ToolPlane
    policy: PolicyEngine
    broker: CredentialBroker
    sink: TraceSink
    model_window: int
    tool_definitions: list[dict]         # fixed for the run (§99.2)
    notes: list[str]                     # what the runtime tells the model: budget, staleness

    async def record_intent(self, call: ToolCall, spec: ToolSpec) -> EffectRecord: ...
    async def recorded_result(self, rec: EffectRecord) -> ToolResult: ...
    async def checkpoint_effects(self, results: list[ToolResult]) -> None: ...
    def pending_effect_records(self) -> list[EffectRecord]: ...
    def add_note(self, text: str) -> None: ...
