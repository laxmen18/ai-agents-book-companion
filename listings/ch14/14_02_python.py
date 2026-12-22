THOUGHT_ACTION = re.compile(
    r"Thought:\s*(.+?)\n+Action:\s*(\w+)\[(.*?)\]", re.S)

def step(messages):
    raw = complete(model=MODEL, messages=messages).message.content
    m = THOUGHT_ACTION.search(raw)
    if not m:
        # It answered, or it produced something we cannot parse, and
        # distinguishing those two is itself a heuristic.
        return None, raw
    thought, tool, arg = m.group(1), m.group(2), m.group(3)
    return ToolCall(id=new_id(), name=tool, arguments={"input": arg}), thought
