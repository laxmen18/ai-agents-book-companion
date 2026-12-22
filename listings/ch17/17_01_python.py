def reflect(task: str, max_rounds: int = 2) -> str:
    draft = ask(GENERATE, task).message.content
    for _ in range(max_rounds):
        critique = ask(CRITIQUE, f"{task}\n\nDRAFT:\n{draft}").message.content
        if "NO ISSUES" in critique:
            break
        draft = ask(REVISE,
                    f"{task}\n\nDRAFT:\n{draft}\n\n"
                    f"CRITIQUE:\n{critique}").message.content
    return draft
