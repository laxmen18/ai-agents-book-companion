async def blackboard_agent(self, board: Blackboard, ctx: TeamRun) -> None:
    board.watch(self.watches, self.name)
    while not ctx.should_stop():
        changed = await board.wait_for_change(self.watches, timeout_s=30)
        if changed is None:
            return                                     # quiescence: we are done
        relevant = [board.read(k) for k in self.inputs if board.read(k)]
        out = self.model.contribute(self.role, relevant, ctx.budget)
        for key, value, conf in out.entries:
            try:
                board.write(self.name, key, value, schema=out.schema,
                            supersedes=out.supersedes.get(key), confidence=conf)
            except StaleWrite:
                continue                               # someone corrected it first
