def verify_formulation(original_task: str, csp: dict) -> list[str]:
    """Restate the formalised constraints in plain language, then check them
    against the original request. Catches transcription errors that the
    solver cannot, because the solver has no access to the original."""
    restated = ask(RESTATE_PROMPT, csp=csp).message.content
    check = ask(COMPARE_PROMPT, original=original_task,
                restated=restated).message.content
    return parse_discrepancies(check)
