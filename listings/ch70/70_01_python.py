class ShadowTools:
    # Wraps the production tool registry for a shadow run.
    def __init__(self, live: ToolRegistry, sink: ProposedEffects):
        self.live, self.sink = live, sink

    def call(self, name: str, args: dict, ctx) -> ToolResult:
        spec = self.live.spec(name)
        if spec.side_effects == "none" and spec.shadow_safe:
            return self.live.call(name, args, ctx.with_principal("shadow"))
        self.sink.record(run_id=ctx.run_id, tool=name, args=args)
        return ToolResult.ok(spec.shadow_ack(args))    # a typed, plausible acknowledgement
