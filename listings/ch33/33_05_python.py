def score_batch(candidates: list, goal: str) -> list[tuple[float, Any]]:
    """One call for the whole frontier. Cheaper, and better calibrated,
    because the model sees the alternatives side by side."""
    listing = "\n\n".join(f"[{i}] {c.summary()}" for i, c in enumerate(candidates))
    out = ask(BATCH_EVAL_PROMPT, model=EVAL_MODEL, goal=goal, candidates=listing)
    scores = parse_scores(out.message.content, n=len(candidates))
    # A model asked for 12 scores sometimes returns 11. Fail loudly rather
    # than silently misaligning scores with candidates.
    if len(scores) != len(candidates):
        raise EvaluatorMisalignment(len(scores), len(candidates))
    return list(zip(scores, candidates))
