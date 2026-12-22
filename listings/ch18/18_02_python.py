"""machine.py: the agent as an explicit state machine.

Section 39.7 makes this durable by adding a checkpoint store and a resume
path. Nothing in the state or transition definitions changes there.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class S(str, Enum):
    START = "start"
    AWAITING_MODEL = "awaiting_model"
    EXECUTING_TOOLS = "executing_tools"
    AWAITING_APPROVAL = "awaiting_approval"
    BACKING_OFF = "backing_off"
    ANSWERED = "answered"
    BUDGET_EXHAUSTED = "budget_exhausted"
    FAILED = "failed"


TERMINAL = {S.ANSWERED, S.BUDGET_EXHAUSTED, S.FAILED}
SUSPENDABLE = {S.AWAITING_APPROVAL, S.BACKING_OFF, S.AWAITING_MODEL}


@dataclass
class RunState:
    """Everything needed to resume. If it is not in here, it is not durable."""
    run_id: str
    state: S = S.START
    step: int = 0
    messages: list = field(default_factory=list)
    pending_calls: list = field(default_factory=list)
    seen_calls: dict[str, int] = field(default_factory=dict)
    repeats: int = 0
    tokens_in: int = 0
    started_at: float = 0.0                 # from the start event, not a clock
    resume_at: float | None = None          # BACKING_OFF wakes here
    approval_id: str | None = None          # AWAITING_APPROVAL waits on this
    answer: str | None = None
    note: str | None = None                 # why the last transition happened
