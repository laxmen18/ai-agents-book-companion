@dataclass
class Claim:
    """What a worker knows about the run it is holding. Ephemeral: it
    exists for one claim and is not written anywhere."""
    run_id: str
    priority: int = 0
    steps: int = 0                          # transitions since this claim


def should_yield(self, claim: Claim) -> bool:
    """Return the worker to the pool even though this run could continue."""
    if self.cfg.preempt and self.store.waiting(above=claim.priority) > 0:
        return True                                           # preemption
    if self.cfg.max_steps_per_claim is None:
        return False
    if claim.steps >= self.cfg.max_steps_per_claim:           # fairness, and
        return self.store.waiting(at=claim.priority) > 0      # only if it helps
    return False
