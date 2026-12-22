def play(self) -> "Sim":
    durable.CLOCK = self.clock
    try:
        self.store.create(RunState.new("r", goal=GOAL, principal="support"))
        self.check()
        while self.choices:
            what = self.choices.pick(self.possible())
            self.trail.append(what)
            self.do(what)
            self.check()
    finally:
        durable.CLOCK = lambda: time.time()
    return self
