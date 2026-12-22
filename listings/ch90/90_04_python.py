class McpToolSource:
    # Adapter: MCP server -> ToolSpecs; ToolCall -> MCP request; response -> ToolResult.
    def __init__(self, session: McpSession, allowlist: Allowlist,
                 reviewed: ReviewedVersions, timeout_s: float = 30.0):
        self.session, self.allowlist, self.reviewed = session, allowlist, reviewed
        self.timeout_s = timeout_s

    async def specs(self) -> list[ToolSpec]:
        listed = await self.session.list_tools()
        specs = []
        for t in listed:
            key = (self.session.server_id, t.name)
            if key not in self.allowlist:
                continue
            if description_hash(t) != self.reviewed.hash_for(key):
                raise ToolDescriptionChanged(key)          # section 90.3: re-review
            specs.append(ToolSpec(name=f"{self.session.alias}.{t.name}",
                                  description=t.description,
                                  parameters=t.input_schema,
                                  effect=self.allowlist[key].effect,
                                  source="mcp"))
        return specs

    async def call(self, call: ToolCall, ctx: RunContext) -> ToolResult:
        resp = await self.session.call_tool(
            call.name.split(".", 1)[1], call.arguments,
            timeout_s=self.timeout_s)
        return self.to_result(resp)

    def to_result(self, resp) -> ToolResult:      # also used when a task completes
        return ToolResult.untrusted(content=resp.content,          # chapter 62
                                    structured=getattr(resp, "structured", None),
                                    is_error=resp.is_error)
