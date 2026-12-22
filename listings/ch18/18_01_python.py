for step in range(1, self.max_steps + 1):
    completion = complete(...)          # state: waiting on the model
    if not completion.message.tool_calls:
        return Result(...)              # state: terminal
    for call in completion.message.tool_calls:
        observation = self.registry.execute(call)   # state: executing tools
