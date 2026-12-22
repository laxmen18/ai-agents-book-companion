def unsupported_claims(trace: Trace, messages: list[Message]) -> list[Claim]:
    """Assertions in the agent's own text that no tool result supports.
    Run this over failed traces; the earliest hit is usually the cause."""
    tool_text = "\n".join(m.content or "" for m in messages if m.role == "tool")
    out = []
    for step, m in enumerate(messages):
        if m.role != "assistant" or not m.content:
            continue
        for claim in extract_factual_claims(m.content):     # one model call
            if not supported_by(claim, tool_text):
                out.append(Claim(step=step, text=claim, supported=False))
    return out
