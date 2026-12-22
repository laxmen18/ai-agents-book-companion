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
