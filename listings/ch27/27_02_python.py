def truncate_observations(msgs: list[Message], registry,
                          recent_intact: int = 3) -> list[Message]:
    """Shrink tool results in place. Structure is untouched, so
    invariant 3 cannot be violated by construction."""
    out, n = [], len(msgs)
    for i, m in enumerate(msgs):
        if m.role != "tool" or i >= n - recent_intact * 2:
            out.append(m)                       # recent observations stay whole
            continue
        tool = registry.by_call_id(m.tool_call_id)
        budget = tool.observation_budget if tool else 400
        out.append(replace(m, content=shrink(m.content, budget, tool)))
    return out


def shrink(text: str, budget_chars: int, tool) -> str:
    if len(text) <= budget_chars:
        return text
    strategy = tool.truncation if tool else "head_tail"      # section 21.4.2
    if strategy == "head_tail":
        half = budget_chars // 2 - 40
        body = f"{text[:half]}\n[... {len(text) - budget_chars} chars ...]\n{text[-half:]}"
    elif strategy == "structural":
        body = keep_schema_drop_rows(text, budget_chars)
    else:
        body = text[:budget_chars]
    return body + f"\n[truncated from {len(text)} chars]"
