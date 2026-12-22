ALWAYS = {"work": 100, "say": 20, "tool_fault": 24, "crash": 14, "tick": 20,
          "model_fault": 8, "cancel": 1}

def possible(self) -> list[str]:
    """What can happen now, each as often as it should be likely. The
    list depends on the state: nobody answers a run that is not
    waiting, and nothing is replayed from an empty dead-letter queue."""
    state = load(self.store, "r")
    out = [what for what, weight in self.ALWAYS.items() for _ in range(weight)]
    if state.status is RunStatus.SUSPENDED:
        out += ["person"] * 50 + ["tick"] * 30
    if dead_letters(self.store):
        out += ["replay"] * 30
    return out
