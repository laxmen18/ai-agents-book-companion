"""tools.py: the registry and the dispatcher."""
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]          # JSON Schema for the arguments object
    handler: Callable[..., str]     # returns text the model will read


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools = {t.name: t for t in tools}

    def definitions(self) -> list[dict]:
        # Sorted, because dict order variation changes the serialized prefix
        # and silently destroys the prompt cache (section 10.2.3).
        return [
            {"name": t.name, "description": t.description, "parameters": t.schema}
            for t in sorted(self._tools.values(), key=lambda t: t.name)
        ]

    def execute(self, call) -> str:
        tool = self._tools.get(call.name)
        if tool is None:
            # A model-readable error, not an exception. The agent can recover
            # from this on the next step; it cannot recover from a traceback.
            available = ", ".join(sorted(self._tools))
            return f"ERROR: no tool named {call.name!r}. Available: {available}"
        try:
            return str(tool.handler(**call.arguments))
        except TypeError as exc:
            return f"ERROR: wrong arguments for {call.name}: {exc}"
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"
