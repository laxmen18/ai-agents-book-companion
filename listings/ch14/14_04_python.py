# ---------------------------------------------------------------- text-based
ACTION_RE = re.compile(r"Thought:\s*(.+?)\n+Action:\s*(\w+)\[(.*?)\]\s*$", re.S)

def step_text(messages, registry) -> tuple[str | None, str]:
    # Returns (observation, thought). observation is None when it answered.
    raw = complete(model=MODEL, messages=messages,
                   stop=["\nObservation:"]).message.content or ""
    m = ACTION_RE.search(raw)
    if m is None:
        return None, raw                       # answered, or unparseable
    thought, tool, arg = m.group(1).strip(), m.group(2), m.group(3)
    call = ToolCall(id=new_id(), name=tool, arguments={"input": arg})
    return registry.execute(call), thought


# ---------------------------------------------------------------- native
def step_native(messages, registry) -> tuple[list[str] | None, str]:
    completion = complete(model=MODEL, messages=messages,
                          tools=registry.definitions())
    thought = completion.message.content or ""
    if not completion.message.tool_calls:
        return None, thought                   # answered
    return ([registry.execute(c) for c in completion.message.tool_calls],
            thought)
