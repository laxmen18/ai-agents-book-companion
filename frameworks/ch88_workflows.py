#!/usr/bin/env python3
"""Chapter 88: the refund workflow of section 88.4, run on LlamaIndex Workflows.

    pip install -r frameworks/requirements.txt
    python3 frameworks/ch88_workflows.py

The same task as ch88_langgraph.py, written as steps that consume and emit
events. The pause for a person is two events: one the workflow emits and the
caller sees on the stream, one the caller sends back.
"""
import asyncio

from workflows import Context, Workflow, step
from workflows.events import (Event, HumanResponseEvent, InputRequiredEvent,
                              StartEvent, StopEvent)

REFUNDS: list[dict] = []


class ToolResults(Event):
    results: list


class NeedsApproval(InputRequiredEvent):       # the caller sees this on the stream
    call: dict


class HumanDecision(HumanResponseEvent):            # and sends this back
    call: dict
    answer: str


def scripted_model(seen: list) -> dict:
    if seen:
        return {"text": f"Done: {seen[-1]}", "tool_calls": []}
    return {"text": "", "tool_calls": [{"name": "issue_refund",
                                        "args": {"order": "o_17", "amount": 49.0}}]}


class RefundWorkflow(Workflow):
    @step
    async def think(self, ctx: Context, ev: StartEvent | ToolResults
                    ) -> NeedsApproval | ToolResults | StopEvent:
        response = scripted_model(ev.results if isinstance(ev, ToolResults) else [])
        if not response["tool_calls"]:
            return StopEvent(result=response["text"])
        refund = next((c for c in response["tool_calls"]
                       if c["name"] == "issue_refund"), None)
        if refund:
            return NeedsApproval(call=refund)
        return ToolResults(results=["(other tools)"])

    @step
    async def approve(self, ctx: Context, ev: HumanDecision) -> ToolResults:
        if ev.answer != "approve":
            return ToolResults(results=[f"refund denied: {ev.answer}"])
        REFUNDS.append(ev.call["args"])
        return ToolResults(results=["refund ok"])


async def one_run(answer: str) -> dict:
    before = len(REFUNDS)
    handler = RefundWorkflow(timeout=30).run(ticket="t_88213")
    asked = None
    async for ev in handler.stream_events():
        if isinstance(ev, NeedsApproval):
            asked = {"call": ev.call, "refunds when asked": len(REFUNDS) - before}
            handler.ctx.send_event(HumanDecision(call=ev.call, answer=answer))
    return {"asked": asked, "result": await handler, "refunds": len(REFUNDS) - before}


def main() -> None:
    import importlib.metadata as md
    print("llama-index-workflows", md.version("llama-index-workflows"))
    for answer in ("approve", "not today"):
        print(f"  {answer!r}: {asyncio.run(one_run(answer))}")


if __name__ == "__main__":
    main()
