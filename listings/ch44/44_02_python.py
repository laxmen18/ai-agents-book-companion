def test_budget_is_never_exceeded(self):
    for state in STATES:                          # a corpus of run states
        ctx = self.assemble(state, window=WINDOW)
        self.assertLessEqual(ctx.token_count, WINDOW - RESERVE, state.step)

def test_what_the_run_was_told_survives(self):
    told = "A person has answered your request for help: use the staging database."
    for step in (2, 13, 40, 80):
        ctx = self.assemble(state_on_step(step, 60_000, told=told), window=WINDOW)
        self.assertIn("use the staging database", ctx.messages[-1].content, step)

def test_prefix_is_stable_under_suffix_change(self):
    watcher = PrefixWatcher()
    for step in range(1, 30):
        ctx = self.assemble(state_on_step(step), window=WINDOW)
        static = ctx.messages[0].content + ctx.messages[1].content.split("## progress")[0]
        self.assertIsNone(watcher.check(static, step))   # section 30.7.3
