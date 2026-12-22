def check_resource(principal: Principal, tool: Tool, args: dict) -> str | None:
    """Check 4. Runs after the resource is loaded, before the handler."""
    for field, kind in tool.effect.resource_fields.items():   # {"order_id": "order"}
        value = args.get(field)
        if value is None:
            continue
        owner = OWNERSHIP[kind](value)                   # resolve the owner
        if owner is None:
            return tool_error(f"{tool.name} failed",
                              because=f"no {kind} with id {value!r}",
                              now_what=f"check the id, or search for the {kind}")
        if not principal.may_access(kind, owner):
            AUDIT.deny(principal, tool, field, value)     # logged in full
            return DENIED                                 # told in the vaguest terms
    return None
