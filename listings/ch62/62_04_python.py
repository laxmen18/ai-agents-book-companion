class Controller:
    def __init__(self, privileged, quarantined):
        self.p, self.q, self.vars = privileged, quarantined, {}

    def quarantine(self, instruction: str, untrusted: str,
                   schema: type[BaseModel] | None = None) -> str:
        out = self.q.run(instruction, untrusted, schema=schema)  # no tools
        name = f"$V{len(self.vars) + 1}"
        self.vars[name] = out
        return name                              # the privileged side sees this

    def resolve_for_tool(self, arg: str, expected: type) -> Any:
        v = self.vars.get(arg, arg)
        return expected.model_validate(v)        # typed, or refused
