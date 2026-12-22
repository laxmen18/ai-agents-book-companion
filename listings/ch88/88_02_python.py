def make_nodes(assembler, gateway, tools, policy, store):
    def model_node(state: State) -> dict:
        rs = store.run_state(state["run_id"])            # durable facts: pins, plan, effects
        ctx = assembler.assemble(rs, budget=rs.context_budget,
                                 history=state["messages"])
        response = gateway.complete(ctx.to_request())
        return {"messages": [to_lc_message(response)]}

    def tool_node(state: State) -> dict:
        rs = store.run_state(state["run_id"])
        out = []
        for call in state["messages"][-1].tool_calls:
            decision = policy.evaluate(to_tool_call(call), rs.context())
            if decision.kind == "deny":
                out.append(tool_message(call, error=decision.as_model_error()))
                continue
            result = tools.call(to_tool_call(call), rs.context())   # ledger, idempotency
            out.append(tool_message(call, content=result.for_model()))
        return {"messages": out}

    return model_node, tool_node
