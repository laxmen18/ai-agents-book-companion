def step(messages, tools):
    completion = complete(model=MODEL, messages=messages, tools=tools)
    thought = completion.message.content          # prose, may be None
    calls = completion.message.tool_calls         # already structured
    return calls, thought
