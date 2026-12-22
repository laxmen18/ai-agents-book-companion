def open(self, state: RunState, reason: str) -> None:
    """Arm the deadline for a wait that began at `state.seq`. If the
    run has moved on by the time it fires, it does nothing."""
    self.timers.set(f"escalation:{state.run_id}:{state.seq}", state.run_id,
                    _now() + self.deadline_s, "deadline",
                    {"if_seq": state.seq, "reason": f"nobody answered in time: {reason}"})
