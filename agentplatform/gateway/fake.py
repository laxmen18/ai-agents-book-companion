"""fake.py: providers that answer from a script (sections 44.4 and 97.7.1).

`FakeProviders` is a transport: give it to any adapter. Per provider model it
plays a script of outcomes: an answer, or an error in that provider's own
wire format, or a hang. It records every request body it was sent, which is
what the prefix-stability tests compare. `health(model, error_rate)` makes a
model fail a share of calls at random, for the outage simulations.
"""
from __future__ import annotations

import asyncio
import json
import random
from collections import defaultdict, deque
from dataclasses import dataclass, field


@dataclass
class Answer:
    text: str = "ok"
    tool_calls: list[tuple[str, str, dict]] = field(default_factory=list)  # (id, name, args)
    input_tokens: int = 1000
    cached: int = 0
    output_tokens: int = 50
    reasoning: int = 0
    refuse: bool = False
    delay_s: float = 0.0


@dataclass
class Fail:
    status: int
    kind: str = ""                   # provider A's error type, or provider B's code
    retry_after: float | None = None
    message: str = ""


@dataclass
class Hang:
    seconds: float = 3600.0


class FakeProviders:
    def __init__(self, seed: int = 0):
        self.scripts: dict[str, deque] = defaultdict(deque)
        self.default: dict[str, Answer] = {}
        self.error_rate: dict[str, tuple[float, Fail]] = {}
        self.sent: list[tuple[str, dict]] = []          # (provider model, body)
        self.rng = random.Random(seed)

    def script(self, model: str, *outcomes) -> "FakeProviders":
        self.scripts[model].extend(outcomes)
        return self

    def answer(self, model: str, answer: Answer) -> "FakeProviders":
        self.default[model] = answer
        return self

    def health(self, model: str, error_rate: float, fail: Fail | None = None) -> None:
        self.error_rate[model] = (error_rate, fail or Fail(529, "overloaded_error"))

    def calls(self, model: str | None = None) -> list[dict]:
        return [b for m, b in self.sent if model is None or m == model]

    async def __call__(self, url: str, body: bytes, headers: dict, timeout: float):
        req = json.loads(body)
        model = req["model"]
        self.sent.append((model, req))
        if self.scripts[model]:
            outcome = self.scripts[model].popleft()
        else:
            rate, fail = self.error_rate.get(model, (0.0, None))
            outcome = fail if fail and self.rng.random() < rate else \
                self.default.get(model, Answer())
        if isinstance(outcome, Hang):
            await asyncio.sleep(outcome.seconds)
        if isinstance(outcome, Fail):
            return self._error("chat/completions" in url, outcome)
        if outcome.delay_s:
            await asyncio.sleep(outcome.delay_s)
        body = self._b(outcome) if "chat/completions" in url else self._a(outcome)
        return 200, {}, json.dumps(body).encode()

    @staticmethod
    def _error(b_format: bool, f: Fail):
        if b_format:
            err = {"error": {"code": f.kind, "message": f.message}}
            if f.retry_after is not None:
                err["error"]["retry_after_ms"] = int(f.retry_after * 1000)
            return f.status, {}, json.dumps(err).encode()
        headers = {"Retry-After": str(f.retry_after)} if f.retry_after is not None else {}
        return f.status, headers, json.dumps({"type": "error", "error": {
            "type": f.kind, "message": f.message}}).encode()

    @staticmethod
    def _a(a: Answer) -> dict:
        content = ([{"type": "text", "text": a.text}] if a.text else []) + [
            {"type": "tool_use", "id": i, "name": n, "input": args} for i, n, args in a.tool_calls]
        stop = "refusal" if a.refuse else "tool_use" if a.tool_calls else "end_turn"
        return {"content": content, "stop_reason": stop,
                "usage": {"input_tokens": a.input_tokens - a.cached,
                          "cache_read_input_tokens": a.cached,
                          "output_tokens": a.output_tokens + a.reasoning}}

    @staticmethod
    def _b(a: Answer) -> dict:
        msg = {"role": "assistant", "content": a.text or None}
        if a.tool_calls:
            msg["tool_calls"] = [{"id": i, "type": "function", "function": {
                "name": n, "arguments": json.dumps(args)}} for i, n, args in a.tool_calls]
        finish = "content_filter" if a.refuse else "tool_calls" if a.tool_calls else "stop"
        return {"choices": [{"message": msg, "finish_reason": finish}],
                "usage": {"prompt_tokens": a.input_tokens,
                          "prompt_tokens_details": {"cached_tokens": a.cached},
                          "completion_tokens": a.output_tokens + a.reasoning,
                          "completion_tokens_details": {"reasoning_tokens": a.reasoning}}}
