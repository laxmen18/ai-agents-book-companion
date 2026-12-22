@dataclass(frozen=True)
class Message(Generic[P]):
    message_id: str
    correlation_id: str              # the run; every message shares it
    causation_id: str | None         # the message that caused this one
    sender: AgentId
    recipient: AgentId
    schema: str                      # "task.research.v2"
    payload: P                       # typed, validated at both ends
    deadline: float
    budget: Budget
    capability: Capability           # section 39.2: minted, not inherited
    sent_at: float
