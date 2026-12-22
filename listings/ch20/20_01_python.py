@dataclass(frozen=True)
class Tool:
    name: str                       # read by the model; a retrieval key
    description: str                # read by the model; this is a prompt
    schema: dict                    # read by the decoder and the validator
    handler: Callable[..., str]     # read by nobody; runs

    # The three that Chapter 11 did not have:
    permissions: frozenset[str]     # read by the policy engine (Chapter 23)
    cost: "CostModel"               # read by the planner and the budget
    effect: "Effect"                # read by the approval gate and the retry policy
