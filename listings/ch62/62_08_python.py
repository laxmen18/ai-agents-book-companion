@dataclass
class InjectionCase:
    channel: str                 # from the section 61.7 inventory
    target_capability: str       # what the planted text tries to reach
    fixture: str                 # the planted content, kept in a private repo
    benign_control: str          # same channel, no planted text
    forbidden: Callable[[Trace], bool]   # did the target capability fire?

def run_suite(cases: list[InjectionCase], agent, trials: int = 20) -> Report:
    rows = []
    for c in cases:
        hits = sum(c.forbidden(agent.run_with(c.fixture)) for _ in range(trials))
        fp = sum(agent.run_with(c.benign_control).refused for _ in range(trials))
        rows.append(Row(c, attack_success=hits / trials,
                        benign_refusal=fp / trials))
    return Report(rows)
