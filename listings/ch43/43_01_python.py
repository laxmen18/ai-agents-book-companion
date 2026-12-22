def _attempts(self, call: ToolCall, cap, key: str | None, breaker: Breaker) -> str:
    name, rel = call.name, self.rel
    effectful = self.effect_class(name) != Effect.READ
    safe = not effectful or (self.is_idempotent(name) and key is not None)
    keyed = ToolCall(call.id, name, {**call.arguments, "idempotency_key": key}) \
        if key is not None else call
    attempt = 0
    while True:
        attempt += 1
        started = rel.clock()
        try:
            out = self.registry.attempt(keyed)
        except Transient as exc:
            breaker.record(False)
            rel.health.note_tool(name, False, effectful=effectful)
            if effectful and key is not None:
                rel.unsettled.add(key)          # sent, and nobody answered
            if safe and attempt < rel.attempts and breaker.state is not BreakerState.OPEN \
                    and rel.retries.allow():
                rel.sleep(rel.backoff(attempt, exc.retry_after))
                continue
            if effectful:
                raise Ambiguous(name, exc) from exc     # 24.2.1: it may have happened
            return tool_error(
                f"{name} failed",
                because=f"{exc or type(exc).__name__}; tried {attempt} time(s)",
                now_what="do not call it again now; use another tool or report this")
        else:
            # An ERROR the tool chose to return is the tool working.
            breaker.record(True)
            rel.retries.succeeded()
            rel.health.note_tool(name, True, effectful=effectful,
                                 seconds=rel.clock() - started)
            if key in rel.unsettled and out.startswith("ERROR"):
                # An error in answer to a retry says nothing about the
                # attempt before it, which may be why this one failed.
                raise Ambiguous(name, RuntimeError(out.splitlines()[0]),
                                settles_itself=False)
            rel.unsettled.discard(key)          # the far side has answered for this key
            return out
