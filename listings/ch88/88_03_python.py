from workflows import Context, Workflow, step
from workflows.events import (Event, HumanResponseEvent, InputRequiredEvent,
                              StartEvent, StopEvent)

class ToolResults(Event):
    results: list

class NeedsApproval(InputRequiredEvent):       # the caller sees this on the stream
    call: dict

class HumanDecision(HumanResponseEvent):            # and sends this back
    call: dict
    answer: str

class RefundWorkflow(Workflow):
    @step
    async def think(self, ctx: Context, ev: StartEvent | ToolResults
                    ) -> NeedsApproval | ToolResults | StopEvent:
        response = await llm_with_tools.achat(await build_messages(ctx, ev))
        if not response.tool_calls:
            return StopEvent(result=response.text)
        refund = find_call(response, "issue_refund")
        if refund:
            return NeedsApproval(call=refund)
        return ToolResults(results=await run_tools(response.tool_calls))

    @step
    async def approve(self, ctx: Context, ev: HumanDecision) -> ToolResults:
        if ev.answer != "approve":
            return ToolResults(results=[f"refund denied: {ev.answer}"])
        return ToolResults(results=[await issue_refund(ev.call)])
