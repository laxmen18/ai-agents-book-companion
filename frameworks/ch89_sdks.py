#!/usr/bin/env python3
"""Chapter 89: three things section 89.1 says about a provider SDK, run on one,
and section 89.4.1's filter, run on Semantic Kernel.

    pip install -r frameworks/requirements.txt
    python3 frameworks/ch89_sdks.py

No key and no network: the model is a `Model` subclass that answers from a
script, and tracing is switched off, because the SDK's default exporter posts
to its provider.
"""
import asyncio
import json
from typing import Any

from agents import (Agent, FunctionTool, GuardrailFunctionOutput,
                    InputGuardrailTripwireTriggered, ModelResponse, RunContextWrapper,
                    Runner, Usage, function_tool, input_guardrail, set_tracing_disabled)
from agents.exceptions import UserError
from agents.models.interface import Model
from openai.types.responses import (ResponseFunctionToolCall, ResponseOutputMessage,
                                    ResponseOutputText)

set_tracing_disabled(True)

SCHEMA = {"type": "object",
          "properties": {"order": {"type": "string"}, "amount": {"type": "number"}},
          "required": ["order", "amount"], "additionalProperties": False}


class Scripted(Model):
    """Asks for one refund, then reports what the tool said."""
    async def get_response(self, system_instructions, input, model_settings, tools,
                           output_schema, handoffs, tracing, *, previous_response_id=None,
                           conversation_id=None, prompt=None) -> ModelResponse:
        items = input if isinstance(input, list) else []
        outputs = [i for i in items
                   if isinstance(i, dict) and i.get("type") == "function_call_output"]
        if outputs:
            out = ResponseOutputMessage(
                id="msg_1", role="assistant", status="completed", type="message",
                content=[ResponseOutputText(text=f"Done: {outputs[-1]['output']}",
                                            type="output_text", annotations=[])])
        else:
            out = ResponseFunctionToolCall(
                name="issue_refund", call_id="call_1", type="function_call",
                arguments=json.dumps({"order": "o_17", "amount": 49.0}))
        return ModelResponse(output=[out], usage=Usage(), response_id=None)

    def stream_response(self, *args, **kwargs):
        raise NotImplementedError


def refund_tool(made: list, **options) -> FunctionTool:
    """Section 89.1.3's `expose`, cut down: the schema comes from a registry
    and is not generated, and the handler asks a policy before it acts."""
    async def invoke(ctx: RunContextWrapper[Any], args_json: str) -> str:
        args = json.loads(args_json)
        if ctx.context.get("deny"):
            return "ERROR not permitted\nCAUSE policy refund.limit"
        made.append(args)
        return "refund ok"
    return FunctionTool(name="issue_refund", description="Refund an order.",
                        params_json_schema=SCHEMA, on_invoke_tool=invoke, **options)


def support(tool: FunctionTool, **options) -> Agent:
    return Agent(name="Support", instructions="Help the customer.", tools=[tool],
                 model=Scripted(), **options)


async def tool_from_a_registry() -> dict:
    made: list = []
    agent = support(refund_tool(made))
    allowed = await Runner.run(agent, "refund my grinder", context={})
    refunds = len(made)
    denied = await Runner.run(agent, "refund my grinder", context={"deny": True})
    try:
        @function_tool(name_override="issue_refund")
        async def _generated(ctx: RunContextWrapper[Any], **args) -> str:
            return "never built"
        open_keywords = "accepted"
    except UserError as exc:
        open_keywords = "UserError: " + str(exc).split(".")[0]
    return {"allowed": allowed.final_output, "refunds": refunds,
            "denied": denied.final_output.splitlines()[0], "refunds after denial": len(made),
            "decorator over **args": open_keywords}


async def the_sdks_own_pause() -> dict:
    made: list = []
    agent = support(refund_tool(made, needs_approval=True))
    paused = await Runner.run(agent, "refund my grinder", context={})
    while_paused = len(made)
    state = paused.to_state()
    stored = json.dumps(state.to_json())                 # what you would put in a database
    state.approve(paused.interruptions[0])
    resumed = await Runner.run(agent, state)
    return {"final output while paused": paused.final_output,
            "waiting on": [i.name for i in paused.interruptions],
            "refunds while paused": while_paused,
            "state is JSON": stored.startswith("{"),
            "after approval": resumed.final_output, "refunds": len(made)}


async def a_guardrail_beside_the_agent() -> dict:
    """An input guardrail that takes 0.3 s to say no, in both of its modes."""
    found = {}
    for label, parallel in (("in parallel (the default)", True), ("blocking", False)):
        made: list = []

        @input_guardrail(run_in_parallel=parallel)
        async def looks_like_fraud(ctx, agent, user_input) -> GuardrailFunctionOutput:
            await asyncio.sleep(0.3)
            return GuardrailFunctionOutput(output_info="looks like fraud",
                                           tripwire_triggered=True)
        agent = support(refund_tool(made), input_guardrails=[looks_like_fraud])
        try:
            await Runner.run(agent, "refund my grinder", context={})
            found[label] = "no tripwire"
        except InputGuardrailTripwireTriggered:
            found[label] = {"tripped": True, "refunds made first": len(made)}
    return found


async def a_filter_as_the_policy_hook() -> dict:
    """Section 89.4.1, on Semantic Kernel: the filter sees the call first."""
    from semantic_kernel import Kernel
    from semantic_kernel.filters import FilterTypes, FunctionInvocationContext
    from semantic_kernel.functions import FunctionResult, kernel_function

    made, seen = [], []

    class Payments:
        @kernel_function(name="issue_refund", description="Refund an order.")
        def issue_refund(self, order: str, amount: float) -> str:
            made.append((order, amount))
            return "refund ok"

    async def policy_filter(context: FunctionInvocationContext, next) -> None:
        seen.append(context.function.name)
        if context.arguments["amount"] > 100:              # stands in for the policy engine
            context.result = FunctionResult(function=context.function.metadata,
                                            value="ERROR not permitted")
            return                                         # the function does not run
        await next(context)

    kernel = Kernel()
    kernel.add_plugin(Payments(), "payments")
    kernel.add_filter(FilterTypes.FUNCTION_INVOCATION, policy_filter)
    small = await kernel.invoke(plugin_name="payments", function_name="issue_refund",
                                order="o_17", amount=49.0)
    large = await kernel.invoke(plugin_name="payments", function_name="issue_refund",
                                order="o_18", amount=500.0)
    return {"small": small.value, "large": large.value, "filter saw": len(seen),
            "refunds made": len(made)}


def main() -> None:
    import importlib.metadata as md
    print("openai-agents", md.version("openai-agents"),
          "semantic-kernel", md.version("semantic-kernel"))
    for experiment in (tool_from_a_registry, the_sdks_own_pause,
                       a_guardrail_beside_the_agent, a_filter_as_the_policy_hook):
        print(f"\n{experiment.__name__}")
        for what, value in asyncio.run(experiment()).items():
            print(f"  {what:<28} {value}")


if __name__ == "__main__":
    main()
