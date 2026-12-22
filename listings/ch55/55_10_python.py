def click(self, target: int, expect_name: str | None = None, **kw):
    node = ctx.observation.node(target)
    if expect_name and not names_match(node.name, expect_name):
        return ActionResult.mismatch(
            f"element {target} is {node.name!r}, not {expect_name!r}. "
            f"The page may have changed. Re-observe before acting.")
    ...
