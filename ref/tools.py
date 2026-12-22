"""tools.py: the registry and the dispatcher."""
from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]          # JSON Schema for the arguments object
    handler: Callable[..., str]     # returns text the model will read


class Transient(Exception):
    """Not printed here: section 24.1's first failure class. A tool raises
    it to say "this may work next time": a 503, a reset connection, a
    timeout. `retry_after` is the far side's own advice, when it gave any."""

    def __init__(self, why: str = "", retry_after: float | None = None):
        super().__init__(why)
        self.retry_after = retry_after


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

    # --- not printed: what Chapter 43's retry layer asks of a registry --------
    def all(self) -> list[Tool]:
        return sorted(self._tools.values(), key=lambda t: t.name)

    def attempt(self, call) -> str:
        """execute(), except that a Transient failure is raised and not
        rendered: the one layer that retries (24.2, 43.3.1) needs the
        exception, and the model should not be shown a failure that a
        second attempt is about to erase (24.6)."""
        tool = self._tools.get(call.name)
        if tool is None:
            return self.execute(call)
        try:
            return str(tool.handler(**call.arguments))
        except Transient:
            raise
        except TypeError as exc:
            return f"ERROR: wrong arguments for {call.name}: {exc}"
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"

    # --- not printed: what Chapter 32's planner asks of a registry -----------
    def __contains__(self, name) -> bool:
        return name in self._tools

    def __getitem__(self, name: str) -> Tool:
        return self._tools[name]

    def summary(self) -> str:
        """One line per tool, for a prompt that must choose among them."""
        return "\n".join(f"{t.name}: {t.description}"
                         for t in sorted(self._tools.values(), key=lambda t: t.name))
