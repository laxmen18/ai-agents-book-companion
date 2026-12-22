"""autoscale.py: workers from demand for step execution (section 104.2).

Little's law: steps in progress = steps started per second x seconds each
holds a slot. Divide by slots per worker, round up, add headroom. Suspended
runs never count: they hold a row, not a worker.
"""
from __future__ import annotations

import math
from dataclasses import dataclass


def workers_needed(steps_per_s: float, hold_s: float, *, slots: int = 8,
                   headroom: float = 0.20) -> int:
    return math.ceil(math.ceil(steps_per_s * hold_s / slots) * (1 + headroom))


@dataclass(frozen=True)
class ClassSignals:
    runnable_waiting: int             # ready for a step, waiting for a slot
    oldest_runnable_s: float
    slots_in_use: float               # share, 0 to 1
    low_for_s: float                  # how long slots_in_use has been under half
    waiting_for_s: float              # how long runnable_waiting has been over the threshold


TARGET_AGE_S = {"urgent": 2.0, "interactive": 5.0, "standard": 30.0, "batch": 300.0}


def decide(cls: str, s: ClassSignals, *, waiting_threshold: int = 3) -> str:
    if s.oldest_runnable_s > TARGET_AGE_S[cls]:
        return "scale_up_urgent"
    if s.runnable_waiting > waiting_threshold and s.waiting_for_s >= 30:
        return "scale_up"
    if s.slots_in_use < 0.5 and s.low_for_s >= 600:
        return "scale_down"
    return "hold"
