def sub_context(instruction: str, material: list[str], schema: type[T],
                deps, budget: Budget) -> T:
    """Runs in its own context. The parent sees ONLY the typed result."""
    scratch = Context.fresh(system=FOCUSED_PROMPT, budget=budget)
    scratch.add_all(material)                  # 40k tokens, discarded after
    result = deps.model.structured(scratch, instruction, schema)
    deps.trace.record_subcontext(instruction, tokens=scratch.tokens_used,
                                 result=result)
    return result                              # the only thing that survives
