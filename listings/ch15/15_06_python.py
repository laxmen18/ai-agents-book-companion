def should_replan(step, observation, spend) -> str | None:
    if isinstance(observation, str) and observation.startswith("ERROR"):
        return f"step {step.id} failed"
    if step.expects and not _satisfies(observation, step.expects):
        return f"step {step.id} returned {_shape(observation)}, not {step.expects}"
    if spend.fraction_spent > 0.6 and spend.fraction_done < 0.4:
        return "on track to exhaust budget"
    return None
