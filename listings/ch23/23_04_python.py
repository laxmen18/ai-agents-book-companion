def check_limits(tool, args: dict, overrides: dict[str, Limit]) -> str | None:
    """Check 3b. Returns an error, or None, or raises NeedsApproval."""
    for limit in LIMITS.get(tool.name, []):
        limit = overrides.get(f"{tool.name}.{limit.field}", limit)
        value = args.get(limit.field)
        if value is None or value <= limit.maximum:
            continue
        if limit.requires_approval:
            raise NeedsApproval(tool=tool.name, field=limit.field, value=value)
        return tool_error(f"{tool.name} rejected",
                          because=f"{limit.field} is {value}, over the "
                                  f"limit of {limit.maximum}",
                          now_what=f"reduce {limit.field}, or escalate to a "
                                   f"human with request_approval()")
    return None
