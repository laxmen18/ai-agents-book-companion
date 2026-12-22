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


# ---------------------------------------------------------------------------
# Not printed in Chapter 9: decoding input that may be anything (section 44.4).
# decode() above is written for a response of the right shape with, at worst,
# unparseable arguments. A real endpoint also returns error bodies with a 200,
# null messages, tool calls with no function, and HTML. These two make every
# one of those the same typed failure, so that nothing downstream sees a
# KeyError from the middle of a parser.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ParseFailed:
    """A response that could not be used, as a value: why, the text, and
    what the provider says it charged for it. An answer nobody can read
    was still generated and is still on the bill."""
    why: str
    raw: str
    input_tokens: int = 0
    output_tokens: int = 0


class MalformedResponse(MalformedToolCall):
    """The response as a whole is not a completion. A MalformedToolCall, so
    that code written against Chapter 9 already handles it."""

    def __init__(self, why: str, raw: str, input_tokens: int = 0, output_tokens: int = 0):
        Exception.__init__(self, why)
        self.call_id, self.raw_arguments, self.why = "", raw, why
        self.input_tokens, self.output_tokens = input_tokens, output_tokens


def _billed(raw: Any) -> tuple[int, int]:
    """The usage a response reports, when it is enough of a response to
    report any. Anything that is not a count is no count."""
    usage = raw.get("usage") if isinstance(raw, dict) else None
    if not isinstance(usage, dict):
        return 0, 0

    def count(key: str) -> int:
        n = usage.get(key)
        return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0
    return count("prompt_tokens"), count("completion_tokens")


def parse_model_output(raw: Any, adapter: "Adapter | None" = None) -> "Completion | ParseFailed":
    """decode(), total. Whatever `raw` is, the result is a Completion the
    loop can use or a ParseFailed it can act on. It does not raise."""
    text = raw if isinstance(raw, str) else json.dumps(raw, default=str)
    text = text[:2000]
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            return ParseFailed(f"not JSON: {exc}", text)
    failed = lambda why: ParseFailed(why, text, *_billed(raw))
    try:
        completion = (adapter or ProviderA()).decode(raw)
    except MalformedToolCall as exc:
        return failed(str(exc))
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        return failed(f"not the shape of a completion: {type(exc).__name__}: {exc}")
    message = completion.message
    if message.content is not None and not isinstance(message.content, str):
        return failed("the content is not text")
    for call in message.tool_calls:
        if not isinstance(call.name, str) or not call.name:
            return failed("a tool call with no name")
        if not isinstance(call.arguments, dict):
            return failed(f"the arguments of {call.name} are not an object")
        if not isinstance(call.id, str) or not call.id:
            return failed(f"the call to {call.name} has no id to answer")
    if not message.tool_calls and not (message.content or "").strip():
        return failed("an empty completion: no text and no tool calls")
    return completion


class Total(Adapter):
    """Any adapter, with a decode() that raises MalformedToolCall or
    nothing. Register this one."""

    def __init__(self, inner: Adapter):
        self.inner = inner

    def encode_tools(self, tools):
        return self.inner.encode_tools(tools)

    def encode_messages(self, messages):
        return self.inner.encode_messages(messages)

    def decode(self, response):
        out = parse_model_output(response, self.inner)
        if isinstance(out, ParseFailed):
            raise MalformedResponse(out.why, out.raw, out.input_tokens, out.output_tokens)
        return out


# ---------------------------------------------------------------------------
# The two functions the rest of the book calls (section 9.4.2, second listing).
# ---------------------------------------------------------------------------
from typing import Callable

Transport = Callable[[dict], dict]       # provider request in, response out

_ROUTES: list[tuple[str, Adapter, Transport]] = []
DEFAULT_MODEL = "your-model-id"          # one place, so a listing can omit it


def register(prefix: str, adapter: Adapter, transport: Transport) -> None:
    """Route model names starting with `prefix`. Later registrations win."""
    _ROUTES.insert(0, (prefix, adapter, transport))


def complete(*, model: str, messages: list[Message], tools: list[dict] = (),
             **params: Any) -> Completion:
    """The loop's call: a conversation and a tool set in, one completion out."""
    for prefix, adapter, transport in _ROUTES:
        if model.startswith(prefix):
            break
    else:
        raise UnknownModel(f"no route for model {model!r}; call register()")
    request: dict[str, Any] = {"model": model,
                               "messages": adapter.encode_messages(messages),
                               **params}
    if tools:
        request["tools"] = adapter.encode_tools(list(tools))
    return adapter.decode(transport(request))


def ask(template: str, text: str | None = None, *, model: str | None = None,
        temperature: float | None = None, **fields: Any) -> Completion:
    """The one-shot call: no tools, no history. `template` has its {fields}
    filled in. With `text`, the template is the system prompt and `text`
    the user message; without, the filled template is the user message."""
    prompt = template.format(**fields) if fields else template
    messages = ([Message("system", prompt), Message("user", text)]
                if text is not None else [Message("user", prompt)])
    params = {} if temperature is None else {"temperature": temperature}
    return complete(model=model or DEFAULT_MODEL, messages=messages, **params)


class UnknownModel(Exception):
    pass


# --- not printed -------------------------------------------------------------
def clear_routes() -> None:
    _ROUTES.clear()


def http_transport(url: str, api_key_env: str = "OPENAI_API_KEY",
                   timeout: float = 120.0) -> Transport:
    """A transport for any endpoint that speaks ProviderA's wire format.

    Standard library only, and one attempt per call on purpose: exactly one
    layer retries (43.3.1), and it is not this one. What a failing endpoint
    needs, a breaker and a run that waits, is reliability.ReliableGateway.
    """
    import os, urllib.request

    def send(request: dict) -> dict:
        body = json.dumps(request).encode()
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {os.environ[api_key_env]}"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    return send
