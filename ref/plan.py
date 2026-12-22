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

    def dependents(self, step_id: str) -> set[str]:
        """Every step downstream of `step_id`: the blast radius (15.2.2)."""
        out, frontier = set(), {step_id}
        while frontier:
            nxt = {s.id for s in self.steps
                   if (set(s.depends_on) | _refs(s)) & frontier} - out
            out |= nxt
            frontier = nxt
        return out

    @classmethod
    def from_dict(cls, d: dict) -> "Plan":
        return cls(goal=d.get("goal", ""),
                   steps=[Step(id=s["id"], tool=s["tool"], args=s.get("args", {}),
                               depends_on=list(s.get("depends_on", [])),
                               why=s.get("why", ""), expects=s.get("expects"))
                          for s in d.get("steps", [])])


# --- Not printed: helpers named in the listing. ---------------------------
def _strings(v):
    """Every string inside a nested args structure."""
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def _refs(step: Step) -> set[str]:
    return {m[0] for text in _strings(step.args) for m in REF.findall(text)}
