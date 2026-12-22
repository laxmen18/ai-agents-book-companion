def collapse_metrics(ctx: AssembledContext) -> dict:
    verbatim = ctx.segment_tokens["trajectory"] + ctx.segment_tokens["retrieved"]
    summarised = ctx.segment_tokens["compacted"]
    text = "\n".join(m.content or "" for m in ctx.messages)
    return {
        # Falls toward 0 as the run collapses.
        "verbatim_ratio": verbatim / max(1, verbatim + summarised),
        # Identifiers per thousand tokens. Falls as specifics are lost.
        "id_density": 1000 * len(ID_RE.findall(text)) / max(1, count_tokens(text)),
    }
