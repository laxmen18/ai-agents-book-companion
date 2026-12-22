"""planner.py: the planner-executor agent of Chapter 15, as one class.

Not printed whole in the book; its parts are (plan.py, executor.py,
should_replan). Same constructor and Result as agent.Agent, so the harness
of Chapter 19 can compare the two directly (section 19.8).

    plan    one model call; the model must call `submit_plan`
    check   Plan.validate; problems go back to the planner in one message
    run     executor.execute, sequential (Chapter 40 makes it concurrent)
    replan  full replan with everything learned, at most `max_replans` times
    answer  one model call over the results; the model calls `finish`
"""
from __future__ import annotations

import json
import time

from model import Message, complete
from tools import Tool, ToolRegistry
from trace import Trace
from plan import Plan
from executor import execute
from agent import Budget, Result, FINISH

SUBMIT_PLAN = Tool(
    name="submit_plan",
    description=(
        "Submit the complete plan. `steps` is a list of objects with id, tool, "
        "args, depends_on (ids of earlier steps), why (one line) and, optionally, "
        "expects. An argument may reference an earlier step's output as "
        "${step_id.field}; for text output the field is ignored and the whole "
        "text is substituted."),
    schema={"type": "object",
            "properties": {"goal": {"type": "string"},
                           "steps": {"type": "array", "items": {"type": "object"}}},
            "required": ["goal", "steps"], "additionalProperties": False},
    handler=lambda goal, steps: "received",
)

PLANNING = """
You are the planner. Do not answer the question yet. Write a plan that gathers
the evidence needed, using only these tools:

{tools}

Call submit_plan exactly once."""

ANSWERING = """
You are given the task and the results of executing a plan. Answer the task from
the results, citing files and line numbers. Call finish with the answer."""


class PlannerExecutor:
    def __init__(self, instructions: str, registry: ToolRegistry, model: str,
                 budget: Budget | None = None, max_replans: int = 2):
        self.instructions = instructions
        self.registry = registry
        self.model = model
        self.budget = budget or Budget()
        self.max_replans = max_replans

    # -- model calls, traced ----------------------------------------------
    def _call(self, trace, step, messages, tools, purpose):
        t0 = time.perf_counter()
        c = complete(model=self.model, messages=messages, tools=tools)
        trace.record(step=step, kind="model", name=self.model, started_at=t0,
                     duration_ms=(time.perf_counter() - t0) * 1000,
                     input_tokens=c.input_tokens, output_tokens=c.output_tokens,
                     attributes={"purpose": purpose, "stop_reason": c.stop_reason})
        return c

    def run(self, task: str) -> Result:
        trace = Trace()
        tool_block = json.dumps(self.registry.definitions(), indent=1)
        messages = [Message("system", self.instructions + PLANNING.format(tools=tool_block)),
                    Message("user", task)]
        names = {d["name"] for d in self.registry.definitions()}
        step, results, plan = 0, {}, None

        for attempt in range(self.max_replans + 1):
            step += 1
            c = self._call(trace, step, messages, [_definition(SUBMIT_PLAN)], "plan")
            messages.append(c.message)
            calls = [x for x in c.message.tool_calls if x.name == "submit_plan"]
            if not calls:
                return Result(None, step, "error", messages, trace, "planner did not submit a plan")
            try:
                plan = Plan.from_dict(calls[0].arguments)
            except (KeyError, TypeError) as exc:
                problems = [f"malformed step: {exc!r}"]
            else:
                problems = plan.validate(names)
            if problems:
                messages.append(Message("tool", tool_call_id=calls[0].id,
                                        content="REJECTED\n" + "\n".join(problems)))
                continue

            out = execute(plan, self.registry, trace, self.budget)
            results = out["results"]
            step += len(plan.steps)
            if out["stopped"]:
                return Result(None, step, "budget", messages, trace, out["stopped"])
            if not out["failed"] or attempt == self.max_replans:
                break
            # Full replan (15.4.2): hand back everything learned.
            messages.append(Message("tool", tool_call_id=calls[0].id, content=(
                "EXECUTED with failures; write a new plan.\n" + _summarise(results))))

        if plan is None or not results:
            return Result(None, step, "error", messages, trace, "no executable plan")

        step += 1
        answer_msgs = [Message("system", self.instructions + ANSWERING),
                       Message("user", f"Task: {task}\n\nResults:\n{_summarise(results)}")]
        c = self._call(trace, step, answer_msgs, [_definition(FINISH)], "answer")
        fin = [x for x in c.message.tool_calls if x.name == "finish"]
        if fin:
            return Result(fin[0].arguments.get("answer", ""), step, "finished",
                          messages + answer_msgs + [c.message], trace)
        return Result(c.message.content, step, "answered",
                      messages + answer_msgs + [c.message], trace)


def _definition(tool: Tool) -> dict:
    return {"name": tool.name, "description": tool.description, "parameters": tool.schema}


def _summarise(results: dict, limit: int = 3000) -> str:
    parts = []
    for k, v in results.items():
        text = v if isinstance(v, str) else json.dumps(v)
        parts.append(f"[{k}]\n{text[:limit]}")
    return "\n\n".join(parts)
