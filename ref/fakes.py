"""fakes.py: deterministic stand-ins for a model provider.

Every test in this repository runs against these. They produce responses in
ProviderA's wire format (Chapter 9), so the adapter's decode path is exercised
exactly as it would be against a real endpoint.
"""
from __future__ import annotations

import itertools
import json
from typing import Any, Callable, Iterable

import model

_ids = itertools.count(1)


def response(content: str | None = None,
             calls: Iterable[tuple[str, dict]] = (),
             finish: str | None = None,
             usage: tuple[int, int] = (100, 10)) -> dict:
    """One ProviderA chat-completions response."""
    tool_calls = [{"id": f"call_{next(_ids)}", "type": "function",
                   "function": {"name": n, "arguments": json.dumps(a)}}
                  for n, a in calls]
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg,
                         "finish_reason": finish or ("tool_calls" if tool_calls else "stop")}],
            "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}}


Step = dict | Callable[[dict], dict]


class ScriptedTransport:
    """Replays a fixed script. Each entry is a response, or a function of the
    request that returns one. Records every request it was sent."""

    def __init__(self, script: list[Step]):
        self.script = list(script)
        self.requests: list[dict] = []

    def __call__(self, request: dict) -> dict:
        self.requests.append(request)
        if not self.script:
            raise AssertionError(f"script exhausted after {len(self.requests) - 1} calls")
        step = self.script.pop(0)
        return step(request) if callable(step) else step


class PolicyTransport:
    """A model that is a Python function of the conversation so far.

    `policy(messages) -> response` sees the provider-format message list, so a
    test can write a small deterministic agent brain and let the real loop,
    registry and trace run around it.
    """

    def __init__(self, policy: Callable[[list[dict]], dict]):
        self.policy = policy
        self.requests: list[dict] = []

    def __call__(self, request: dict) -> dict:
        self.requests.append(request)
        prompt_tokens = sum(len(json.dumps(m)) for m in request["messages"]) // 4
        out = self.policy(request["messages"])
        out.setdefault("usage", {})["prompt_tokens"] = prompt_tokens
        return out


def use(transport, prefix: str = "fake") -> None:
    """Route model names starting with `prefix` to `transport`."""
    model.register(prefix, model.Total(model.ProviderA()), transport)


# ---------------------------------------------------------------------------
# Section 44.4: record once, replay for ever, and notice when it goes stale
# ---------------------------------------------------------------------------
import hashlib
import time


def prompt_sha256(request: dict) -> str:
    """The lookup key of a recorded response: everything the model was
    sent, in a canonical form. A prompt that changes by one character is a
    different key, on purpose."""
    seen = {k: request[k] for k in ("messages", "tools") if k in request}
    return hashlib.sha256(json.dumps(seen, sort_keys=True, separators=(",", ":"))
                          .encode()).hexdigest()


class Recorder:
    """A transport that passes requests through to a real one and keeps
    what came back, in the fixture format of section 44.4."""

    def __init__(self, inner, clock=time.time):
        self.inner, self.clock = inner, clock
        self.fixtures: list[dict] = []

    def __call__(self, request: dict) -> dict:
        t0 = time.perf_counter()
        response = self.inner(request)
        usage = response.get("usage", {})
        self.fixtures.append({
            "fixture_id": f"fx_{len(self.fixtures):04d}",
            "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock())),
            "model": request.get("model", ""),
            "prompt_sha256": prompt_sha256(request),
            "response": response,
            "usage": {"input": usage.get("prompt_tokens", 0),
                      "output": usage.get("completion_tokens", 0)},
            "latency_ms": round((time.perf_counter() - t0) * 1000)})
        return response

    def dump(self) -> str:
        return "\n".join(json.dumps(f, sort_keys=True) for f in self.fixtures) + "\n"


class FixtureMissing(AssertionError):
    pass


class FixtureStale(AssertionError):
    pass


class ReplayTransport:
    """Recorded responses, played back by prompt. Two ways to fail, both
    loud: a prompt nobody recorded (the prompt changed: record again), and
    a fixture recorded against a model this run is not using (the test
    would pass against a system that no longer exists)."""

    def __init__(self, fixtures: Iterable[dict], model: str | None = None):
        self.by_prompt = {f["prompt_sha256"]: f for f in fixtures}
        self.model = model
        self.served: list[str] = []

    @classmethod
    def load(cls, text: str, model: str | None = None) -> "ReplayTransport":
        return cls([json.loads(line) for line in text.splitlines() if line.strip()], model)

    def __call__(self, request: dict) -> dict:
        key = prompt_sha256(request)
        fixture = self.by_prompt.get(key)
        if fixture is None:
            raise FixtureMissing(f"no recorded response for prompt {key[:12]}; "
                                 f"{len(self.by_prompt)} fixtures loaded")
        if self.model is not None and fixture["model"] != self.model:
            raise FixtureStale(f"{fixture['fixture_id']} was recorded against "
                               f"{fixture['model']!r}; this run uses {self.model!r}")
        self.served.append(fixture["fixture_id"])
        return json.loads(json.dumps(fixture["response"]))      # a copy: callers mutate
