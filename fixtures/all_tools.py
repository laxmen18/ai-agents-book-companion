"""all_tools.py: every tool registry the fixtures build, by name.

Chapter 44's contract tests run over all of them, so a tool added to any
fixture is under the contract the day it is added.
"""
from __future__ import annotations

import codebase_tools
import migration
import repair
import support_desk
import triage
try:
    import workbench                    # Chapter 41's fixture: Python 3.11 (41.3)
except SyntaxError:
    workbench = None
from reliability import with_ask_human
from tools import ToolRegistry


def registries() -> dict[str, ToolRegistry]:
    found = {
        "codebase": codebase_tools.make_registry(codebase_tools.ORDERS_SERVICE),
        "codebase, informative": codebase_tools.make_registry(codebase_tools.ORDERS_SERVICE,
                                                               informative=True),
        "support desk": with_ask_human(support_desk.make_tools(support_desk.World())).registry,
        "migration": migration.make_registry(migration.World()),
        "repair": repair.plane(repair.Repo()).registry,
        "triage": triage.plane(triage.Desk()).registry,
    }
    if workbench is not None:
        found["workbench"] = workbench.plane(workbench.Bench()).registry
    return found


def every_tool():
    """(fixture, tool) for each tool in each registry."""
    for fixture, registry in registries().items():
        for tool in registry.all():
            yield fixture, tool
