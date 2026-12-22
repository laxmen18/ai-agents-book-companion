"""agent.py: the reference implementation, version 1, hardened (section 11.6).

The naive version is agent_v1.py, exactly as printed in section 11.2.5. This
file is that loop plus the six changes in the table of section 11.6.4:

    three budgets with a named reason      Budget                  (11.6.1)
    loop detection by fingerprint          call_fingerprint        (11.6.2)
    structured tool errors                 tool_error              (11.6.3)
    a finish tool, exit as an event        FINISH                  (11.2.4)
    context-overflow guard before the call fit_to_window           (11.6.4)
    trace emission                         Trace                   (11.3.3)

Chapter 18 lifts this loop's state into machine.py without changing behaviour.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field

from model import Message, complete                    # Chapter 9
from tools import Tool, ToolRegistry                   # section 11.2.3
from trace import Trace                                # section 11.3.1


# --- 11.6.1 ---------------------------------------------------------------
@dataclass
class Budget:
    max_steps: int = 20
    max_input_tokens: int = 400_000
    max_seconds: float = 300.0

    def exceeded(self, *, steps: int, input_tokens: int,
                 elapsed: float) -> str | None:
        if steps >= self.max_steps:
            return f"step budget: {steps}"
        if input_tokens >= self.max_input_tokens:
            return f"token budget: {input_tokens}"
        if elapsed >= self.max_seconds:
            return f"time budget: {elapsed:.0f}s"
        return None


# --- 11.6.2 ---------------------------------------------------------------
def call_fingerprint(call) -> str:
    """Identify a tool call by what it does, not by its call id."""
    canonical = json.dumps(call.arguments, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(f"{call.name}:{canonical}".encode()).hexdigest()[:16]


# --- 11.6.3 ---------------------------------------------------------------
def tool_error(what: str, *, because: str, now_what: str) -> str:
    """The error format used for the rest of this book.

    what      the operation that failed, in the model's vocabulary
    because   the specific cause, naming the offending value
    now_what  a concrete next action, not advice
    """
    return f"ERROR {what}\nCAUSE {because}\nNEXT  {now_what}"


# --- 11.2.4, mechanism 2 ----------------------------------------------------
FINISH = Tool(
    name="finish",
    description=("Call this exactly once, when you have the answer. The run ends "
                 "when you call it. Put the complete answer, with the evidence "
                 "it rests on, in `answer`."),
    schema={"type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"], "additionalProperties": False},
    handler=lambda answer: answer,
)


# --- 11.6.4: the emergency guard. Truncates, which loses information; the
# steady-state design is Chapter 30's assembler. -----------------------------
def estimate_tokens(messages: list[Message]) -> int:
    """Four characters per token: crude, provider-independent, and biased
    high for code, which is the safe direction for a guard."""
    chars = 0
    for m in messages:
        chars += len(m.content or "")
        chars += sum(len(c.name) + len(json.dumps(c.arguments)) for c in m.tool_calls)
    return chars // 4 + 4 * len(messages)


def fit_to_window(messages: list[Message], limit: int) -> tuple[list[Message], int]:
    """Drop the oldest assistant turns (each with its tool results) until the
    estimate fits. Keeps the system message, the task, and the latest turn.
    Returns the new list and how many messages were dropped."""
    if estimate_tokens(messages) <= limit:
        return messages, 0
    head, body = messages[:2], messages[2:]
    # Group the body into turns: an assistant message and the tool results
    # that answer it. A tool result without its call is a protocol error on
    # every provider, so groups are dropped whole or not at all.
    turns: list[list[Message]] = []
    for m in body:
        if m.role == "assistant" or not turns:
            turns.append([m])
        else:
            turns[-1].append(m)

    def note(n: int) -> Message:
        return Message(role="user", content=(
            f"[{n} earlier messages were removed to fit the context window. "
            "Re-read anything you still need.]"))

    dropped = 0
    while len(turns) > 1:
        dropped += len(turns.pop(0))
        candidate = head + [note(dropped)] + [m for t in turns for m in t]
        if estimate_tokens(candidate) <= limit:
            return candidate, dropped
    # Only the latest turn is left and it still does not fit. Send it anyway:
    # the provider's error is more informative than anything we could invent.
    return head + [note(dropped)] + turns[0], dropped


@dataclass
class Result:
    answer: str | None
    steps: int
    stopped_because: str        # finished | answered | budget | loop | error
    messages: list[Message] = field(default_factory=list)
    trace: Trace = field(default_factory=Trace)
    detail: str | None = None   # which budget, which error


class Agent:
    def __init__(self, instructions: str, registry: ToolRegistry, model: str,
                 budget: Budget | None = None, context_window: int = 128_000,
                 max_repeats: int = 3):
        self.instructions = instructions
        # The finish tool is part of every hardened agent's tool set.
        self.registry = ToolRegistry(list(registry._tools.values()) + [FINISH])
        self.model = model
        self.budget = budget or Budget()
        self.context_window = context_window
        self.max_repeats = max_repeats

    def run(self, task: str) -> Result:
        trace = Trace()
        messages = [Message(role="system", content=self.instructions),
                    Message(role="user", content=task)]
        seen_calls: dict[str, int] = {}
        repeats, tokens_in, t_start = 0, 0, time.perf_counter()

        def result(answer, step, why, detail=None):
            return Result(answer=answer, steps=step, stopped_because=why,
                          messages=messages, trace=trace, detail=detail)

        step = 0
        while True:
            over = self.budget.exceeded(steps=step, input_tokens=tokens_in,
                                        elapsed=time.perf_counter() - t_start)
            if over:
                return result(None, step, "budget", over)
            step += 1

            # Leave room for the response: guard at 90% of the window.
            messages, dropped = fit_to_window(messages, int(self.context_window * 0.9))

            t0 = time.perf_counter()
            try:
                completion = complete(model=self.model, messages=messages,
                                      tools=self.registry.definitions())
            except Exception as exc:
                trace.record(step=step, kind="model", name=self.model, started_at=t0,
                             duration_ms=(time.perf_counter() - t0) * 1000,
                             error=repr(exc)[:200])
                return result(None, step, "error", repr(exc))
            tokens_in += completion.input_tokens
            trace.record(step=step, kind="model", name=self.model, started_at=t0,
                         duration_ms=(time.perf_counter() - t0) * 1000,
                         input_tokens=completion.input_tokens,
                         output_tokens=completion.output_tokens,
                         attributes={"stop_reason": completion.stop_reason,
                                     "n_tool_calls": len(completion.message.tool_calls),
                                     "dropped_messages": dropped})
            messages.append(completion.message)

            if not completion.message.tool_calls:
                # Mechanism 1: accepted, but recorded as the weaker exit.
                return result(completion.message.content, step, "answered")

            for call in completion.message.tool_calls:
                if call.name == "finish":
                    answer = call.arguments.get("answer", "")
                    messages.append(Message(role="tool", tool_call_id=call.id,
                                            content="finished"))
                    trace.record(step=step, kind="tool", name="finish",
                                 started_at=time.perf_counter(), duration_ms=0.0,
                                 attributes={"answer_chars": len(answer)})
                    return result(answer, step, "finished")

                t1 = time.perf_counter()
                fp = call_fingerprint(call)
                if fp in seen_calls:
                    observation = (
                        f"REPEAT: you already called {call.name} with these exact "
                        f"arguments at step {seen_calls[fp]} and got the result above. "
                        f"Try something different, or stop and report what you found.")
                    repeats += 1
                else:
                    seen_calls[fp] = step
                    observation = self.registry.execute(call)
                trace.record(step=step, kind="tool", name=call.name, started_at=t1,
                             duration_ms=(time.perf_counter() - t1) * 1000,
                             error=(observation[:200]
                                    if observation.startswith(("ERROR", "REPEAT")) else None),
                             attributes={"arguments": call.arguments,
                                         "observation_chars": len(observation)})
                messages.append(Message(role="tool", tool_call_id=call.id,
                                        content=observation))
            if repeats >= self.max_repeats:
                return result(None, step, "loop", f"{repeats} repeated calls")
