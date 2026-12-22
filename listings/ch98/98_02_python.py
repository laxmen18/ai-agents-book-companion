class S(str, Enum):
    START = "start"
    AWAITING_MODEL = "awaiting_model"
    EXECUTING_TOOLS = "executing_tools"
    AWAITING_SUBTASKS = "awaiting_subtasks"      # new: bounded sub-tasks (§98.3.2)
    AWAITING_APPROVAL = "awaiting_approval"
    NEEDS_BUDGET = "needs_budget"                # §43.5: suspend, do not kill
    MODEL_PAUSED = "model_paused"                # new: gateway PauseRequested (§97.3)
    BACKING_OFF = "backing_off"
    CANCELLING = "cancelling"                    # new: draining in-flight effects
    ANSWERED = "answered"
    BUDGET_EXHAUSTED = "budget_exhausted"
    CANCELLED = "cancelled"                      # new
    FAILED = "failed"

TERMINAL = {S.ANSWERED, S.BUDGET_EXHAUSTED, S.CANCELLED, S.FAILED}
SUSPENDED = {S.AWAITING_SUBTASKS, S.AWAITING_APPROVAL, S.NEEDS_BUDGET,
             S.MODEL_PAUSED, S.BACKING_OFF}      # holds no worker
