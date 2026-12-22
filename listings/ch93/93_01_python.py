@dataclass
class Prediction:
    expected_effects: list[str]        # "file build/ removed", "3 rows updated"
    expected_success: float            # the model's own estimate, often miscalibrated
    reversible: bool
    notes: str

class BeliefState(Protocol):           # what the check reads from, and writes to, the run
    def belief_summary(self) -> str: ...            # the agent's picture of the world
    def current_subgoal(self) -> str: ...
    def record_surprise(self, action: ToolCall, surprise: float) -> None: ...

def predict_then_act(state: BeliefState, action: ToolCall, model, tools,
                     policy) -> StepResult:
    spec = tools.spec(action.name)
    if spec.effect_class == "read_only":
        return tools.execute(action)                           # no prediction for reads

    pred = model.predict_effect(state.belief_summary(), action, spec)   # one call, cheap model
    intent = state.current_subgoal()

    if not model.consistent(pred.expected_effects, intent):             # does it do what
        return StepResult.reconsider(action, pred,                      # we meant?
                                     reason="predicted effect does not match subgoal")
    if not pred.reversible and pred.expected_success < policy.min_confidence_irreversible:
        return StepResult.escalate(action, pred)                        # §65: ask a person

    result = tools.execute(action)
    surprise = model.compare(pred, result)                              # predicted vs. actual
    state.record_surprise(action, surprise)                             # a free diagnostic
    return result
