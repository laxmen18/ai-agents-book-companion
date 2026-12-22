"""scheduler.py: which run gets the next worker. Section 40.4.

Two halves. The ORDER BY in the store's claim decides who is taken next:
priority, then whoever gave a worker back longest ago, then age. This file
is the other half: when a worker should give a run back although the run
could continue.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class SchedConfig:
    max_steps_per_claim: int | None = 10    # None: hold the run until it stops
    preempt: bool = True                    # yield to higher priority at once


@dataclass
class Claim:
    """What a worker knows about the run it is holding. Ephemeral: it
    exists for one claim and is not written anywhere."""
    run_id: str
    priority: int = 0
    steps: int = 0                          # transitions since this claim


class Scheduler:
    def __init__(self, store, cfg: SchedConfig | None = None):
        self.store, self.cfg = store, cfg or SchedConfig()

    def should_yield(self, claim: Claim) -> bool:
        """Return the worker to the pool even though this run could continue."""
        if self.cfg.preempt and self.store.waiting(above=claim.priority) > 0:
            return True                                           # preemption
        if self.cfg.max_steps_per_claim is None:
            return False
        if claim.steps >= self.cfg.max_steps_per_claim:           # fairness, and
            return self.store.waiting(at=claim.priority) > 0      # only if it helps
        return False
