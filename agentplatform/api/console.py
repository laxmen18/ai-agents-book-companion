"""console.py: the operator console's controls and views (sections 103.3, 103.4).

The kill switch as scoped halts with who may pull each and what it takes;
releasing a halt needs the owner and a note. Content in the console is shown
only to people who could have seen it themselves; platform on-call sees
structure, and content only by a recorded break-glass. The live-runs screen
sorts by "most likely to need attention", the diff view finds where two runs
part, and the approval inbox denies in bulk but never approves in bulk.
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass

WHO_MAY = {
    "run":      {"principal", "product_team", "platform_oncall"},
    "product":  {"product_owner", "platform_oncall", "platform_security"},
    "tool":     {"tool_owner", "platform_oncall", "platform_security"},
    "platform": {"platform_oncall_lead", "platform_security_lead"},
}


class Refused(Exception):
    pass


@dataclass(frozen=True)
class Operator:
    name: str
    roles: frozenset[str]


class Controls:
    def __init__(self, store, audit, tools=None, clock=time.time):
        self.store, self.audit, self.tools, self.clock = store, audit, tools, clock

    def _check(self, scope: str, who: Operator) -> None:
        if not (who.roles & WHO_MAY[scope]):
            raise Refused(f"{who.name} may not halt a {scope}")

    async def halt_run(self, run_id: str, who: Operator, reason: str) -> None:
        self._check("run", who)
        await self.store.request_cancel(run_id, f"{who.name}: {reason}")
        self.audit.append("killswitch.run", product="platform", run_id=run_id, by=who.name)

    async def halt_product(self, product: str, who: Operator, *, typed: str, reason: str) -> int:
        self._check("product", who)
        if typed != product:
            raise Refused("type the product's name to confirm")
        self.store.halt(product, reason)
        running = self.store._x("SELECT run_id FROM runs WHERE product=? AND status NOT IN "
                                "('completed','finished')", (product,)).fetchall()
        for (run_id,) in running:
            await self.store.request_cancel(run_id, f"product halted: {reason}")
        self.audit.append("killswitch.product", product=product, by=who.name, reason=reason)
        return len(running)

    def halt_tool(self, ref: str, who: Operator, reason: str) -> None:
        """In-flight calls complete; the tool is unavailable from now (99.6)."""
        self._check("tool", who)
        name = ref.partition("@")[0]
        self.tools.executor.breakers.opened[name] = float("inf")
        self.tools.executor.breakers.cooldown_s = float("inf")
        self.audit.append("killswitch.tool", product="platform", tool=ref, by=who.name)

    async def halt_platform(self, first: Operator, second: Operator, reason: str) -> None:
        """Two people: stopping everything stops Pager too (103.3.1)."""
        if first.name == second.name:
            raise Refused("the platform switch needs two different people")
        self._check("platform", first)
        self._check("platform", second)
        self.store.halt("platform", reason)
        for (run_id,) in self.store._x("SELECT run_id FROM runs WHERE status NOT IN "
                                       "('completed','finished')").fetchall():
            await self.store.request_cancel(run_id, f"platform halted: {reason}")
        self.audit.append("killswitch.platform", product="platform", by=f"{first.name}+{second.name}")

    def release(self, scope: str, who: Operator, note: str) -> None:
        """Deliberate: the owner, and what was fixed."""
        if not note.strip():
            raise Refused("say what was fixed before releasing a halt")
        need = {"product_owner"} if scope != "platform" else {"platform_oncall_lead"}
        if not (who.roles & need):
            raise Refused(f"{who.name} may not release {scope}")
        self.store.resume_scope(scope)
        self.audit.append("killswitch.release", product=scope if scope != "platform" else "platform",
                          by=who.name, note=note)


def visible_content(viewer_perms: frozenset[str], item_tags: frozenset[str], text: str) -> str:
    """Content only for those who could have read it themselves (101.8)."""
    return text if item_tags <= viewer_perms else "[not shown: you do not have access]"


def break_glass(audit, notify, who: Operator, run_id: str, reason: str) -> None:
    if not reason.strip():
        raise Refused("break-glass needs a reason")
    audit.append("console.break_glass", product="platform", run_id=run_id, by=who.name,
                 reason=reason)
    notify(f"break-glass by {who.name} on {run_id}: {reason}")


def attention_order(runs: list[dict]) -> list[dict]:
    """Live runs, most likely to need attention first."""
    def key(r):
        return (0 if r["machine"] == "cancelling" and r.get("effect_in_doubt") else 1,
                -r.get("suspended_s", 0), -r.get("budget_used", 0.0), not r.get("flagged", False))
    return sorted(runs, key=key)


def first_divergence(a: list, b: list) -> int | None:
    """Diff mode: the first step at which two runs' trajectories part."""
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return i
    return None if len(a) == len(b) else min(len(a), len(b))


class Inbox:
    def __init__(self, approvals):
        self.approvals = approvals

    def approve_many(self, ids, who: str):
        raise Refused("effectful actions are approved one at a time; if many are always "
                      "approved, the policy should allow them (section 65.3)")

    def deny_many(self, ids, who: str) -> int:
        for aid in ids:
            self.approvals.decide(aid, who, False)
        return len(ids)

    def policy_candidates(self, *, min_n: int = 20, share: float = 0.95) -> list[str]:
        """The weekly report: request types approved nearly always."""
        seen, ok = Counter(), Counter()
        for r in self.approvals.records.values():
            if r.state in ("approved", "denied"):
                seen[r.req.rule_id] += 1
                ok[r.req.rule_id] += r.state == "approved"
        return sorted(k for k in seen if seen[k] >= min_n and ok[k] / seen[k] > share)
