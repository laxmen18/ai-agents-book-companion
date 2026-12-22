def run(question, max_steps=12):
    state = [Message("system", SYSTEM), Message("user", question)]

    for step in range(max_steps):
        reply = complete(model=MODEL, messages=state, tools=SCHEMAS).message
        state.append(reply)

        if not reply.tool_calls:                    # the model is done talking
            return reply.content

        for call in reply.tool_calls:
            try:
                observation = TOOLS[call.name](**call.arguments)
            except Exception as exc:                # never let a tool kill the run
                observation = f"ERROR {type(exc).__name__}: {exc}"
            state.append(Message("tool", str(observation)[:8000],
                                 tool_call_id=call.id))

    return "step budget exhausted"
