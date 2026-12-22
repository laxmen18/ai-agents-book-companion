import json
from agents import Agent, Runner, FunctionTool, RunContextWrapper

def expose(spec: ToolSpec, plane: ToolPlane, policy: PolicyEngine) -> FunctionTool:
    async def invoke(ctx: RunContextWrapper[RunDeps], args_json: str) -> str:
        call = ToolCall(spec.name, json.loads(args_json))
        decision = policy.evaluate(call, ctx.context.run)      # section 65.4
        if decision.kind == "deny":
            return decision.as_model_error()
        if decision.kind == "approve":
            return await ctx.context.approvals.request_and_wait(call, decision)
        result = await plane.call(call, ctx.context.run)       # ledger, idempotency
        return result.for_model()

    return FunctionTool(name=spec.name, description=spec.description,
                        params_json_schema=spec.input_schema,  # the registry's own
                        on_invoke_tool=invoke)

specs = {s.name: s for s in plane.specs(run.capability)}   # only what this run may use
researcher = Agent(name="PolicyResearcher", instructions=RESEARCH_PROMPT,
                   tools=[expose(specs["search_kb"], plane, policy)])

support = Agent(
    name="Support", instructions=SUPPORT_PROMPT,
    tools=[expose(specs["get_order"], plane, policy),
           expose(specs["issue_refund"], plane, policy),
           researcher.as_tool(tool_name="research_policy",
                              tool_description="Answer a policy question with citations.")])

result = await Runner.run(support, user_message, context=RunDeps(run=run, approvals=gate))
