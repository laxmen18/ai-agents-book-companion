def reusable(node: Node, key: str, deps) -> Outcome | None:
    """The cached outcome for this work, if reusing it is sound."""
    if deps.index is None or deps.tools.effect_class(node.tool) != Effect.READ:
        return None                     # an effect is not reusable from a cache
    cached = deps.index.lookup(key)
    if cached is None or {a.name for a in node.produces} - cached.keys():
        return None
    return Outcome.reused(node.id, cached)
