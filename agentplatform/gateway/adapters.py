"""adapters.py: one adapter per provider, async, with errors normalized (97.2).

Chapter 9's `Adapter` normalized request and response shapes. These add
three things: every provider error becomes one class of section 97.2.2's
taxonomy; encoding is byte-stable, so the provider's prefix cache applies
(section 97.5); and the transport is async with a timeout.

Two wire formats are implemented, because two are enough to show the
problem: provider A's (content blocks, `cache_control` breakpoints, errors
by status code and `retry-after`) and provider B's (choices, string tool
arguments, errors by code in the body). The self-hosted model speaks B's
format, as most self-hosted servers do. The formats are modelled on the
public APIs of two large providers but are not either of them exactly.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from typing import Awaitable, Callable

from agentplatform.gateway.catalogue import ModelEntry
from agentplatform.gateway.errors import ProviderError
from agentplatform.types import Message, ModelRequest, ModelResponse, ToolCall, Usage

# url, body, headers, timeout -> (status, headers, body)
Transport = Callable[[str, bytes, dict, float], Awaitable[tuple[int, dict, bytes]]]


def canonical(obj) -> bytes:
    """The one way the gateway serializes: sorted keys, no spaces, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def stable_tools(tools) -> list[dict]:
    """Tools sorted by name, however the caller supplied them (a list in any
    order, or a set of frozen definitions). Section 97.5.1's regression."""
    return sorted((dict(t) for t in tools), key=lambda t: t["name"])


class ProviderAdapter:
    provider = ""
    url = ""

    def __init__(self, transport: Transport, *, clock=time.monotonic):
        self.transport, self.clock = transport, clock

    # -- encoding ---------------------------------------------------------------
    def body(self, entry: ModelEntry, req: ModelRequest) -> dict:
        raise NotImplementedError

    def encode(self, entry: ModelEntry, req: ModelRequest) -> bytes:
        return canonical(self.body(entry, req))

    def prefix_bytes(self, entry: ModelEntry, req: ModelRequest) -> bytes:
        """The encoding of the stable prefix alone: tools, then the first
        `prefix_end` messages. Two requests with the same logical prefix
        must produce the same bytes here (the contract test of 97.7.1)."""
        head = ModelRequest(messages=req.messages[: req.prefix_end], tools=req.tools,
                            prefix_end=req.prefix_end, max_output=0)
        b = self.body(entry, head)
        b.pop("max_tokens", None)
        return canonical(b)

    def prefix_hash(self, entry: ModelEntry, req: ModelRequest) -> str:
        return hashlib.sha256(self.prefix_bytes(entry, req)).hexdigest()[:16]

    # -- the call ----------------------------------------------------------------
    async def send(self, entry: ModelEntry, req: ModelRequest, *, timeout: float) -> dict:
        body = self.encode(entry, req)
        t0 = self.clock()
        try:
            status, headers, raw = await asyncio.wait_for(
                self.transport(self.url, body, {"content-type": "application/json"}, timeout),
                timeout=max(timeout, 0.001))
        except asyncio.TimeoutError:
            raise ProviderError("timeout", f"no response within {timeout:.1f}s")
        latency_ms = int((self.clock() - t0) * 1000)
        if status >= 400:
            raise self.classify(status, {k.lower(): v for k, v in headers.items()}, raw)
        return {"body": json.loads(raw), "latency_ms": latency_ms}

    def classify(self, status: int, headers: dict, raw: bytes) -> ProviderError:
        raise NotImplementedError

    def decode(self, raw: dict, *, attempt: int) -> ModelResponse:
        raise NotImplementedError


class ProviderAAdapter(ProviderAdapter):
    provider = "provider_a"
    url = "https://provider-a.example/v1/messages"

    def body(self, entry, req):
        system = [m.content for m in req.messages if m.role == "system"]
        msgs = []
        for i, m in enumerate(x for x in req.messages if x.role != "system"):
            if m.role == "tool":
                block = {"role": "user", "content": [{"type": "tool_result",
                                                      "tool_use_id": m.tool_call_id,
                                                      "content": m.content or ""}]}
            elif m.tool_calls:
                block = {"role": "assistant", "content":
                         ([{"type": "text", "text": m.content}] if m.content else []) +
                         [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments}
                          for c in m.tool_calls]}
            else:
                block = {"role": m.role, "content": m.content or ""}
            msgs.append(block)
        out = {"model": entry.provider_model, "max_tokens": req.max_output,
               "system": "\n\n".join(system), "messages": msgs,
               "tools": [{"name": t["name"], "description": t.get("description", ""),
                          "input_schema": t.get("parameters", {})}
                         for t in stable_tools(req.tools)]}
        if req.temperature != 1.0:
            out["temperature"] = req.temperature
        # The platform's cache intent, as this provider wants it: one breakpoint
        # at the end of the stable prefix (explicit-cache models only).
        n_sys = sum(1 for m in req.messages if m.role == "system")
        if entry.cache == "explicit" and req.prefix_end > n_sys and msgs:
            at = min(req.prefix_end - n_sys, len(msgs)) - 1
            out["cache_breakpoint"] = at
        return out

    def classify(self, status, headers, raw):
        try:
            err = json.loads(raw).get("error", {})
        except ValueError:
            err = {}
        kind, msg = err.get("type", ""), err.get("message", "")
        retry_after = float(headers["retry-after"]) if "retry-after" in headers else None
        if status == 429:
            return ProviderError("rate_limited", msg, retry_after=retry_after, status=status)
        if status == 529 or kind == "overloaded_error":
            return ProviderError("overloaded", msg, retry_after=retry_after, status=status)
        if status in (401, 403):
            return ProviderError("auth", msg, status=status)
        if status == 400:
            return ProviderError("invalid_request", msg, status=status)
        if status == 408 or status == 504:
            return ProviderError("timeout", msg, status=status)
        return ProviderError("server_error", msg or f"HTTP {status}", status=status)

    def decode(self, raw, *, attempt):
        b = raw["body"]
        if b.get("stop_reason") == "refusal":
            raise ProviderError("content_refused", "the model declined")
        text = "".join(c["text"] for c in b["content"] if c["type"] == "text") or None
        calls = [ToolCall(c["id"], c["name"], c["input"])
                 for c in b["content"] if c["type"] == "tool_use"]
        u = b.get("usage", {})
        cached = u.get("cache_read_input_tokens", 0)
        usage = Usage(input_tokens=u.get("input_tokens", 0) + cached
                      + u.get("cache_creation_input_tokens", 0),
                      cached_input_tokens=cached, output_tokens=u.get("output_tokens", 0))
        stop = {"end_turn": "stop", "tool_use": "tool_calls", "max_tokens": "length"}.get(
            b.get("stop_reason"), "stop")
        return ModelResponse(message=Message("assistant", text, calls), stop_reason=stop,
                             usage=usage, latency_ms=raw.get("latency_ms", 0),
                             ttft_ms=raw.get("ttft_ms"), attempt=attempt)


class ProviderBAdapter(ProviderAdapter):
    provider = "provider_b"
    url = "https://provider-b.example/v1/chat/completions"

    def body(self, entry, req):
        msgs = []
        for m in req.messages:
            d = {"role": m.role, "content": m.content}
            if m.tool_calls:
                d["tool_calls"] = [{"id": c.id, "type": "function", "function": {
                    "name": c.name, "arguments": canonical(c.arguments).decode()}}
                    for c in m.tool_calls]
            if m.tool_call_id:
                d["tool_call_id"] = m.tool_call_id
            msgs.append(d)
        out = {"model": entry.provider_model, "max_tokens": req.max_output, "messages": msgs,
               "tools": [{"type": "function", "function": {
                   "name": t["name"], "description": t.get("description", ""),
                   "parameters": t.get("parameters", {})}} for t in stable_tools(req.tools)]}
        if req.temperature != 1.0:
            out["temperature"] = req.temperature
        if req.parallel_tools:
            out["parallel_tool_calls"] = True
        return out

    def classify(self, status, headers, raw):
        try:
            err = json.loads(raw).get("error", {})
        except ValueError:
            err = {}
        code, msg = err.get("code", ""), err.get("message", "")
        retry_after = err.get("retry_after_ms")
        retry_after = retry_after / 1000 if retry_after is not None else None
        if status == 429 or code == "rate_limit_exceeded":
            return ProviderError("rate_limited", msg, retry_after=retry_after, status=status)
        if code in ("engine_overloaded", "server_overloaded") or status == 503:
            return ProviderError("overloaded", msg, status=status)
        if code == "content_policy_violation":
            return ProviderError("content_refused", msg, status=status)
        if status in (401, 403) or code == "invalid_api_key":
            return ProviderError("auth", msg, status=status)
        if status == 400:
            return ProviderError("invalid_request", msg, status=status)
        if status == 504:
            return ProviderError("timeout", msg, status=status)
        return ProviderError("server_error", msg or f"HTTP {status}", status=status)

    def decode(self, raw, *, attempt):
        b = raw["body"]
        choice = b["choices"][0]
        msg = choice["message"]
        if choice.get("finish_reason") == "content_filter" or msg.get("refusal"):
            raise ProviderError("content_refused", msg.get("refusal") or "filtered")
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"]["arguments"] or "{}")
            except ValueError:
                raise ProviderError("server_error", "malformed tool arguments")   # retried
            calls.append(ToolCall(c["id"], c["function"]["name"], args))
        u = b.get("usage", {})
        usage = Usage(input_tokens=u.get("prompt_tokens", 0),
                      cached_input_tokens=(u.get("prompt_tokens_details") or {}).get(
                          "cached_tokens", 0),
                      output_tokens=u.get("completion_tokens", 0)
                      - (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0),
                      reasoning_tokens=(u.get("completion_tokens_details") or {}).get(
                          "reasoning_tokens", 0))
        stop = {"stop": "stop", "tool_calls": "tool_calls", "length": "length"}.get(
            choice.get("finish_reason"), "stop")
        return ModelResponse(message=Message("assistant", msg.get("content"), calls),
                             stop_reason=stop, usage=usage, latency_ms=raw.get("latency_ms", 0),
                             ttft_ms=raw.get("ttft_ms"), attempt=attempt)


class SelfHostedAdapter(ProviderBAdapter):
    provider = "self_hosted"
    url = "http://small-model.internal/v1/chat/completions"
