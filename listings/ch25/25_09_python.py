class MCPClient:
    def __init__(self, spec: ServerSpec, namespace: str):
        self.spec, self.ns = spec, namespace
        self.proc = None
        self.tools: dict[str, dict] = {}
        self.definition_hashes: dict[str, str] = {}   # section 25.4

    def tools_for_registry(self) -> list[Tool]:
        """Namespaced, trust-classified, budget-aware."""
        out = []
        for name, defn in sorted(self.tools.items()):
            out.append(Tool(
                name=f"{self.ns}.{name}",              # 1. namespacing
                description=defn["description"],
                schema=defn["inputSchema"],
                handler=partial(self.call, name),
                permissions=self.spec.permissions,     # 2. host-side policy
                cost=self.spec.cost,
                effect=Effect(klass=self.spec.effect_class,   # 3. host declares
                              idempotent_with_key=False,
                              requires_approval=self.spec.requires_approval,
                              trust=Trust.UNTRUSTED),  # 4. always, for a
            ))                                         #    server you do not own
        return out
