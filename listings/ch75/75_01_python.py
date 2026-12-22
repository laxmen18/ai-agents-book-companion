@dataclass(frozen=True)
class ProgressEvent:
    run_id: str
    at: float
    kind: Literal["understood", "plan", "step_started", "step_done",
                  "partial_result", "waiting_on_human", "done", "failed"]
    label: str                  # plain words, from a template per tool/state
    plan_node: str | None = None
    done: int | None = None     # steps completed
    total: int | None = None    # steps planned, if known; None means "unknown"
    detail_ref: str | None = None

LABELS = {
    "search_invoices": "Looking up invoices for {account}",
    "get_ledger_entries": "Reading ledger entries for {account}",
    "post_adjustment": "Posting an adjustment to {account}",
}

def step_label(call: ToolCall) -> str:
    template = LABELS.get(call.name, "Working on it")
    return template.format(**{k: v for k, v in call.arguments.items()
                              if isinstance(v, (str, int))})
