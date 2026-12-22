async def execute(self, call: ToolCall, grant: CredentialGrant,
                  ctx: CallContext) -> ToolResult:
    spec = self.registry.pinned_for_run(ctx.run_id, call.name)
    args = validate_input(spec, call.arguments)          # §23.1; model-readable errors
    started = monotonic()
    with self.tracer.span("tool.execute", ctx.trace, tool=spec.name,
                          version=spec.version, effect=spec.effect.klass) as span:
        box = await self.pools.acquire(spec.image, spec.sandbox)
        try:
            raw = await box.invoke(args, grant=grant.handle,
                                   egress=self.proxy.policy_for(spec, ctx),
                                   timeout=spec.max_duration_s,
                                   cancel=ctx.cancel_scope)
        except SandboxTimeout:
            return ToolResult.error(spec, "timeout", retryable=spec.idempotency != "none")
        finally:
            await self.pools.destroy(box)                  # never reused
        out = validate_output(spec, raw)
        out, redactions = redact_secrets(out)
        out = await spill_if_large(out, self.blobs, limit=self.inline_limit)
        span.set(ms=int((monotonic() - started) * 1000), bytes=out.size,
                 redactions=len(redactions))
        self.metrics.observe(spec, out, started)           # §99.6
        return ToolResult.ok(spec, out, redactions=redactions)
