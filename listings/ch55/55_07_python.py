def click(self, target: int | Coord, ctx) -> ActionResult:
    if isinstance(target, int):
        node = ctx.observation.node(target)
        if node is None:
            return ActionResult.stale(f"element {target} is not in the "
                                      f"current observation; re-observe")
        if node.covered_by:
            return ActionResult.blocked(f"covered by {node.covered_by}")
        if node.disabled:
            return ActionResult.refused(f"{node.name!r} is disabled")
        return self.driver.click_handle(node.handle)
    return self.driver.click_xy(target)        # canvas only
