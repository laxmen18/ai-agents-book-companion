def may_speculate(call: ToolCall, tools: ToolPlane) -> bool:
    return tools.effect_class(call.name) == Effect.READ
