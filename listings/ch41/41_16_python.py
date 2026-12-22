@dataclass
class StepContext:
    """What a step's tool calls need. Ephemeral, like section 39.2's
    RunContext, of which it is a part."""
    tools: Any                              # durable.ToolPlane
    capability: Any
    ledger: Any                             # intent(call) -> rec; commit(rec, call) -> str
    shared: Context = field(default_factory=Context)
    resolve: Callable[[str, list[Any]], Any] = raise_conflict
    pool: ThreadPoolExecutor = field(default_factory=lambda: ThreadPoolExecutor(8))
