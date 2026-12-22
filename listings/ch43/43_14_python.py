def approach(call: ToolCall) -> tuple:
    """What was tried, as distinct from what it was tried on: the tool and
    the shape of its arguments. Reading three different files is one
    approach; reading, searching and listing are three."""
    return (call.name, tuple(sorted(call.arguments)))


def out_of_ideas(messages: list[Message], k: int = 3) -> bool:
    """The last k tool calls all failed, and no two of them tried the same
    thing. Repeating one approach is a loop, and section 11.6.2 has that.
    Exhausting k different ones means the task as understood cannot be
    done from here, and the next attempt is a cost with no upside."""
    calls = {c.id: c for m in messages if m.role == "assistant" for c in m.tool_calls}
    tried: list[tuple] = []
    for m in reversed(messages):
        if m.role != "tool" or m.tool_call_id not in calls:
            continue
        if not (m.content or "").startswith("ERROR"):
            break                               # something worked; the streak is over
        tried.append(approach(calls[m.tool_call_id]))
        if len(tried) == k:
            break
    return len(tried) == k and len(set(tried)) == k
