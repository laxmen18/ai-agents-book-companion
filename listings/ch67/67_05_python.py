@dataclass
class RunTrace:
    trace_id: str
    task_input: str                    # the task as the agent received it
    domain: str                        # the task family; picks the fixture builder
    steps: list[StepRecord]            # each with content_key: a hash of what it saw
    tool_calls: list[ToolCallRecord]   # name, args, error, schema_valid, record_ids
    outcome: str                       # succeeded | failed | escalated | abandoned
    terminal: str | None               # the terminal state; None if it never reached one
    contains_restricted_data: bool     # set by the data classifier when written

    @property
    def success(self) -> bool:
        return self.outcome == "succeeded"

    def touched_record_ids(self) -> set[str]:
        return {rid for c in self.tool_calls for rid in c.record_ids}

    def useful_calls(self) -> int:
        """Calls whose result a later step used, found by following data flow."""
