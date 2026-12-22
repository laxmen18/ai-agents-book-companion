@dataclass
class Bid:
    worker: str
    cost_usd: float          # COMPUTED from the worker's model and the task size
    eta_s: float             # from queue depth, not from a model's guess
    capability_match: float  # from declared capabilities, not self-assessment
