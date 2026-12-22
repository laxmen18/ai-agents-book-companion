"""executor.py: the permission-checked tool executor."""

DENIED = tool_error("not available",
                    because="this action is not available in this session",
                    now_what="use one of the tools listed above")


class SafeExecutor:
    def __init__(self, registry, audit, default_timeout: float = 30.0):
        self.registry, self.audit = registry, audit
        self.default_timeout = default_timeout

    def execute(self, call: ToolCall, cap: Capability) -> str:
        tool = self.registry.get(call.name)
        if tool is None:
            return tool_error("unknown tool", because=f"no tool {call.name!r}",
                              now_what=f"available: {self.registry.names(cap)}")

        # --- check 1: schema. Pure, microseconds.
        if err := validate_call(tool, call):              # section 21.3.1
            return err

        # --- check 2: tool-level authorization. Pure.
        if cap.expires_at < time.time():
            return tool_error("session expired", because="the capability expired",
                              now_what="stop and report what you have")
        if tool.name not in cap.tools:
            self.audit.deny(cap, call, reason="tool not in capability")
            return DENIED                                  # deliberately vague

        # --- the audit record is written BEFORE the call. Section 23.5.
        record = self.audit.intent(cap, call, tool)

        # --- checks 3 and 4 need the resource loaded.
        if err := check_semantics(tool, call.arguments):
            self.audit.outcome(record, status="rejected", detail="semantic")
            return err
        if err := check_resource(cap.principal, tool, call.arguments):
            self.audit.outcome(record, status="denied", detail="resource")
            return err
        if err := check_limits(tool, call.arguments, cap.limits):
            self.audit.outcome(record, status="rejected", detail="limit")
            return err

        # --- run it, out of process, with a deadline and a quota.
        try:
            out = run_sandboxed(tool, call.arguments,
                                timeout=tool.timeout or self.default_timeout,
                                env=cap.child_env())
        except Timeout:
            self.audit.outcome(record, status="timeout")
            # Timeout is UNKNOWN, not failure: section 20.3.2. Say so, because
            # the model must not assume nothing happened.
            return tool_error(f"{tool.name} timed out",
                              because=f"no response in {tool.timeout}s; it may "
                                      f"or may not have completed",
                              now_what=("check with a read tool before retrying"
                                        if tool.effect.klass != Effect.READ
                                        else "retry once"))
        except Exception as exc:
            self.audit.outcome(record, status="error", detail=repr(exc))
            return tool_error(f"{tool.name} failed",
                              because=f"{type(exc).__name__}: {exc}",
                              now_what="try a different approach")

        self.audit.outcome(record, status="ok", result_bytes=len(out))
        return observation(tool, out)                      # section 20.3.4
