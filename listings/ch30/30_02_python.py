def assert_fits(context: AssembledContext, budget: ContextBudget) -> None:
    used = context.token_count
    if used > budget.assembly_ceiling:
        raise ContextOverflow(
            used=used,
            ceiling=budget.assembly_ceiling,
            per_segment=context.segment_tokens,   # for the incident report
        )
