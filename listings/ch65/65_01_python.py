class GatedTool(Tool):        # section 20.3's tool, and two questions its author answers
    def severity(self, args: dict, ctx) -> Severity: ...
    def reversible(self, args: dict, ctx) -> bool: ...

def classify(call: ToolCall, tool: GatedTool, ctx: RunContext) -> Treatment:
    if tool.effect.klass == Effect.READ:
        return Treatment.ALLOW
    severity = tool.severity(call.arguments, ctx)        # amount, audience, scope
    reversible = tool.reversible(call.arguments, ctx)    # and within what window
    if severity is Severity.SEVERE and not reversible:
        return Treatment.APPROVE
    if severity is Severity.SEVERE:
        return Treatment.ALLOW_WITH_UNDO
    return Treatment.ALLOW_AND_RECORD if not reversible else Treatment.ALLOW
