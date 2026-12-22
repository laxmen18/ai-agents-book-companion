def h_model(node) -> float:
    """Estimated remaining steps. Lower is better."""
    out = ask(H_PROMPT, model=SMALL_MODEL,
              goal=node.goal, state=node.summary())
    return float(out.message.content.strip())
