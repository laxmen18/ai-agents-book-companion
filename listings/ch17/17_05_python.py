def reflect(task: str, max_rounds: int = 2) -> tuple[str, str]:
    draft = ask(GENERATE, task).message.content
    seen = {_norm(draft)}
    for r in range(max_rounds):
        critique = ask(CRITIQUE, f"{task}\n\nDRAFT:\n{draft}").message.content
        if "NO ISSUES" in critique:
            return draft, f"clean after {r} rounds"
        draft = ask(REVISE, f"{task}\n\nDRAFT:\n{draft}\n\n"
                            f"CRITIQUE:\n{critique}").message.content
        h = _norm(draft)
        if h in seen:
            # The critic has no stable opinion. Further rounds are noise.
            return draft, f"oscillated at round {r + 1}"
        seen.add(h)
    return draft, "rounds exhausted"
