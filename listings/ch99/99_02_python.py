def select(product: str, capability: Capability, task: str,
           reg: Registry, k: int = 12) -> list[ToolSpec]:
    scoped = [reg.pinned(t, product) for t in reg.product_scope(product)]
    permitted = [t for t in scoped if t.permissions <= capability.permissions]
    core = [t for t in permitted if t.name in reg.core_set(product)]
    rest = [t for t in permitted if t.name not in reg.core_set(product)]
    if len(core) + len(rest) <= reg.max_visible(product):
        chosen = core + rest                            # small scope: show all
    else:
        scores = reg.tool_index.score(task, [t.name for t in rest])
        prior = reg.usage_prior(product, task_family(task))     # from traces
        ranked = sorted(rest, key=lambda t: scores[t.name] * (0.5 + prior[t.name]),
                        reverse=True)
        chosen = core + ranked[:k]
    return sorted(chosen, key=lambda t: t.name)         # stable order: §97.5
