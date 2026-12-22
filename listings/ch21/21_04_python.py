def validate_call(tool: Tool, call: ToolCall) -> str | None:
    """Returns a model-readable error, or None. Runs before the handler."""
    try:
        jsonschema.validate(call.arguments, tool.schema)
    except jsonschema.ValidationError as e:
        # e.path is the field; e.message names the constraint it broke.
        field = ".".join(str(p) for p in e.path) or "(root)"
        allowed = _allowed_values(tool.schema, e.path)
        return tool_error(
            f"{tool.name} rejected an argument",
            because=f"{field}: {e.message}",
            now_what=(f"valid values for {field}: {allowed}" if allowed
                      else f"correct {field} and call {tool.name} again"))
    return None
