def first_error(trace: RunTrace, judge: Model, window: int = 12) -> FirstError | None:
    # Walk the trace in overlapping windows, carrying a compact summary forward,
    # so that each judge call sees a bounded amount of trajectory.
    summary = ""
    for start in range(0, len(trace.steps), window // 2):
        steps = trace.steps[start:start + window]
        resp = judge.complete(FIRST_ERROR_PROMPT.format(
            task=trace.task_input, summary_so_far=summary,
            steps=render_steps(steps, redact_outcome=True)),
            temperature=0, response_schema=FIRST_ERROR_SCHEMA)
        verdict = parse_first_error(resp)
        if verdict.found:
            return FirstError(step=start + verdict.offset,
                              category=verdict.category,
                              explanation=verdict.explanation)
        summary = verdict.summary_for_next_window
    return None
