"""plan.py: the plan representation used for the rest of the book."""
from dataclasses import dataclass, field
from typing import Any
import re

REF = re.compile(r"\$\{(\w+)\.(\w+)\}")


@dataclass
class Step:
    id: str
    tool: str
    args: dict[str, Any]
    depends_on: list[str] = field(default_factory=list)
    why: str = ""                       # one line, for the human reader
    expects: str | None = None          # what the next step assumes (15.4.1)


@dataclass
class Plan:
    goal: str
    steps: list[Step]

    def validate(self, tool_names: set[str]) -> list[str]:
        """Everything checkable without executing anything."""
        errs, seen = [], set()
        for s in self.steps:
            if s.id in seen:
                errs.append(f"duplicate step id {s.id!r}")
            if s.tool not in tool_names:
                errs.append(f"step {s.id}: no tool named {s.tool!r}")
            refs = set(s.depends_on) | {m[0] for text in _strings(s.args)
                                        for m in REF.findall(text)}
            for r in sorted(refs - seen):
                errs.append(f"step {s.id}: references {r!r}, "
                            f"which is not an earlier step")
            seen.add(s.id)
        return errs
