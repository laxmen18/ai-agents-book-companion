def check_command(cmd: str, policy: Policy) -> Decision:
    try:
        parts = shlex.split(cmd)
    except ValueError:
        return Decision.deny("unparseable command")

    # 1. Shell metacharacters mean this is not one command.
    if any(tok in cmd for tok in ("&&", "||", ";", "|", "`", "$(", ">", ">>")):
        return Decision.deny("compound commands are submitted one at a time")

    prog = basename(parts[0])
    rule = policy.rules.get(prog)
    if rule is None:
        return Decision.deny(f"{prog} is not in the allowlist")

    # 2. Per-program argument inspection. This is where the real check is.
    return rule.inspect(parts[1:])
