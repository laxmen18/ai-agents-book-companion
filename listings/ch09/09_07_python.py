"""model.py: one interface over several providers.

The rest of the book depends only on the three dataclasses and complete().
Provider-specific shapes never escape this module.
"""
from dataclasses import dataclass, field
from typing import Any, Literal
import json


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant", "tool"]
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None        # set on role == "tool"


@dataclass(frozen=True)
class Completion:
    message: Message
    stop_reason: Literal["stop", "tool_calls", "length", "refusal", "error"]
    input_tokens: int
    output_tokens: int
    reasoning_tokens: int = 0              # billed, often not returned (section 8.4.3)
    raw: dict[str, Any] = field(default_factory=dict)   # kept for tracing


class Adapter:
    """Subclass per provider. Three methods, no leakage."""

    def encode_tools(self, tools: list[dict]) -> Any:
        raise NotImplementedError

    def encode_messages(self, messages: list[Message]) -> Any:
        raise NotImplementedError

    def decode(self, response: dict) -> Completion:
        raise NotImplementedError


class ProviderA(Adapter):
    STOP = {"stop": "stop", "tool_calls": "tool_calls", "length": "length"}

    def encode_tools(self, tools):
        return [{"type": "function", "function": t} for t in tools]

    def encode_messages(self, messages):
        out = []
        for m in messages:
            if m.role == "tool":
                out.append({"role": "tool", "tool_call_id": m.tool_call_id,
                            "content": m.content or ""})
            elif m.tool_calls:
                out.append({
                    "role": "assistant",
                    "content": m.content,
                    "tool_calls": [
                        {"id": c.id, "type": "function",
                         "function": {"name": c.name,
                                      "arguments": json.dumps(c.arguments)}}
                        for c in m.tool_calls],
                })
            else:
                out.append({"role": m.role, "content": m.content})
        return out

    def decode(self, response):
        choice = response["choices"][0]
        msg = choice["message"]
        calls = []
        for c in msg.get("tool_calls") or []:
            # arguments arrive as a string even under constrained decoding,
            # and a truncated response can still parse: check stop_reason too.
            try:
                args = json.loads(c["function"]["arguments"])
            except json.JSONDecodeError as exc:
                raise MalformedToolCall(c["id"], c["function"]["arguments"]) from exc
            calls.append(ToolCall(id=c["id"], name=c["function"]["name"],
                                  arguments=args))
        usage = response.get("usage", {})
        return Completion(
            message=Message(role="assistant", content=msg.get("content"),
                            tool_calls=calls),
            stop_reason=self.STOP.get(choice.get("finish_reason"), "error"),
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            reasoning_tokens=(usage.get("completion_tokens_details") or {})
                             .get("reasoning_tokens", 0),
            raw=response,
        )


class MalformedToolCall(Exception):
    def __init__(self, call_id: str, raw_arguments: str):
        self.call_id, self.raw_arguments = call_id, raw_arguments
        super().__init__(f"could not parse arguments for {call_id}: {raw_arguments!r}")
