from enum import Enum
from typing import Protocol

class Resolution(Enum):
    RESOLVED = "resolved"
    ESCALATE = "escalate"

class Tool(Protocol):
    name: str
    def run(self, arguments: dict) -> str: ...

class InvoiceLookup:
    name = "lookup_invoice"
    def run(self, arguments: dict) -> str:
        return f"{arguments['invoice_id']}: $49.00, paid twice"

def call_tool(tool: Tool, arguments: dict) -> str:
    return f"[{tool.name}] {tool.run(arguments)}"

print(call_tool(InvoiceLookup(), {"invoice_id": "INV-1042"}))
outcome = Resolution("escalate")
print(outcome, outcome is Resolution.ESCALATE, outcome.value)
