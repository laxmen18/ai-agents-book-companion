def should_retrieve(q: str, ctx: RetrievalContext, deps) -> Decision:
    kind = deps.clf.classify(q)                     # 4 classes, ~40 ms
    if kind is QKind.CHITCHAT:
        return Decision.no("conversational")
    if kind in (QKind.NEEDS_CORPUS, QKind.AMBIGUOUS):
        return Decision.yes(kind.name.lower())

    # PARAMETRIC: the model believes it knows. Check whether it is sure.
    draft = deps.model.draft(q, max_tokens=48, logprobs=True)
    mean_lp = mean(t.logprob for t in draft.tokens if t.is_content)
    if mean_lp < deps.cfg.confidence_floor:         # section 7.3
        return Decision.yes(f"low confidence ({mean_lp:.2f})")
    if mentions_deployment_specific(draft):         # "your", "the account", ...
        return Decision.yes("answer refers to deployment specifics")
    return Decision.no(f"confident parametric ({mean_lp:.2f})")
