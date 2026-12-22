@dataclass(frozen=True)
class ToolPin:
    name: str
    server: str
    version: str
    description_sha256: str        # the text the model will read
    schema_sha256: str
    description_text: str          # kept so a change can be shown as a diff
    schema: dict
    approved_by: str
    approved_at: datetime

def load_tool(t: RemoteTool, pins: dict[str, ToolPin]) -> Tool:
    pin = pins.get(t.name)
    if pin is None:
        raise ToolNotApproved(t.name)
    if sha256(t.description) != pin.description_sha256:
        raise ToolChanged(t.name, "description")      # rug pull or injection
    if sha256(canonical(t.schema)) != pin.schema_sha256:
        raise ToolChanged(t.name, "schema")
    return t.bind(trust=Trust.LOW)                    # its OUTPUT is untrusted
