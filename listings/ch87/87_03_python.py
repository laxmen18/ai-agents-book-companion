def make_model_node(assembler: ContextAssembler, gateway: ModelGateway,
                    to_framework: Callable, from_framework: Callable):
    async def node(fw_state):
        state = from_framework(fw_state)               # framework state -> RunState
        ctx = assembler.assemble(state, budget=state.context_budget)
        response = await gateway.complete(ctx.to_request())
        return to_framework(state.with_model_response(response))
    return node

def make_tool_node(tools: ToolPlane, policy: PolicyEngine,
                   to_framework: Callable, from_framework: Callable):
    async def node(fw_state):
        state = from_framework(fw_state)
        results = []
        for call in state.pending_tool_calls():
            decision = policy.evaluate(call, state.context())
            if decision.kind != "allow":
                results.append(ToolResult.from_decision(call, decision))
                continue
            results.append(await tools.call(call, state.context()))
        return to_framework(state.with_tool_results(results))
    return node
