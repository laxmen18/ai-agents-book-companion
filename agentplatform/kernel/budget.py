"""budget.py: the five-level budget and where it is enforced (section 98.4).

platform > tenant > product > run > step, in dollars. A reservation is held
at every level or at none (section 43.5); the gateway settles it with the
actual cost (section 97.6) through the `TicketBook` below, which maps the
ticket in the CallContext to the run's reservation. Exhaustion is a
transition (to NEEDS_BUDGET or BUDGET_EXHAUSTED), never an exception that
crashes the run.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import Decimal

from agentplatform.types import CostEstimate

_ids = itertools.count(1)


class BudgetExhausted(Exception):
    def __init__(self, level: str, usd: float):
        super().__init__(f"{level} budget cannot cover ${usd:.4f}")
        self.level, self.usd = level, usd


@dataclass
class Level:
    name: str
    limit: float                       # dollars; inf for no limit at this level
    spent: float = 0.0
    held: float = 0.0

    def remaining(self) -> float:
        return self.limit - self.spent - self.held


@dataclass
class BudgetStack:
    levels: list[Level]

    def remaining(self) -> float:
        return min(l.remaining() for l in self.levels)

    def reserve(self, usd: float) -> str | None:
        """Hold `usd` at every level, or at none; the level that refused, or None."""
        for l in self.levels:
            if l.remaining() < usd:
                return l.name
        for l in self.levels:
            l.held += usd
        return None

    def settle(self, reserved: float, actual: float) -> None:
        for l in self.levels:
            l.held -= reserved
            l.spent += actual

    def release_hold(self, usd: float) -> None:
        for l in self.levels:
            l.held -= usd

    def child(self, own: Level) -> "BudgetStack":
        own.limit = min(own.limit, self.remaining())          # never more than the parent has
        return BudgetStack(self.levels + [own])


@dataclass(frozen=True)
class Reservation:
    id: str
    usd: float


@dataclass(frozen=True)
class HeldEstimate(CostEstimate):
    hold: str = ""


def run_allowance(limits) -> Level:
    return Level("run", float(limits.run_usd))


def estimate_summary_cost(cfg) -> float:
    """One summary step: 12,000 tokens in at $3, 400 out at $15, per million
    (the illustrative prices of section 96.3.1), rounded up."""
    return 0.05


class RunBudget:
    """§72.6's reserve, then settle, over §43.5's stack: a reservation is
    held at every level above the run, or at none."""
    last_settled: float                                      # the last call's cost, for its event

    def __init__(self, stack: BudgetStack):
        self.stack = stack
        self.holds: dict[str, float] = {}
        self.open: dict[str, Reservation] = {}
        self.notes = None                   # the run's notes list, set on rebuild (72.6's warning)
        self.warned = False
        self.book = None                    # the TicketBook the gateway settles through
        self.last_settled = 0.0             # what the last settled call cost

    async def reserve(self, estimate: CostEstimate) -> Reservation:   # or BudgetExhausted
        usd = float(estimate.usd)
        name = getattr(estimate, "hold", None)
        if name and name in self.holds:                      # spend a hold by name
            self.stack.release_hold(self.holds.pop(name))
        level = self.stack.reserve(usd)
        if level is not None and self.holds:
            # The final-summary hold (section 98.4): released into the budget for
            # one last step, and the model is told so on the next.
            for held in list(self.holds):
                self.stack.release_hold(self.holds.pop(held))
            level = self.stack.reserve(usd)
            self._note("Budget: this is your last step. Give your final answer now, "
                       "with what you have found and what you could not finish.")
        if level is not None:
            raise BudgetExhausted(level, usd)
        r = Reservation(f"res-{next(_ids)}", usd)
        self.open[r.id] = r
        if self.book is not None:
            self.book.register(self, r)
        return r

    async def settle(self, r: Reservation, actual_usd: float) -> None:
        if self.open.pop(r.id, None) is None:
            raise ValueError(f"reservation {r.id} settled twice")
        self.stack.settle(r.usd, float(actual_usd))
        self.last_settled = float(actual_usd)
        run = self.stack.levels[-1]
        if not self.warned and run.limit and run.spent >= 0.8 * run.limit:
            self.warned = True
            self._note(f"Budget: {run.spent / run.limit:.0%} of this run's budget is spent.")

    def _note(self, text: str) -> None:
        if self.notes is not None and text not in self.notes:
            self.notes.append(text)

    async def release(self, r: Reservation) -> None:     # for a call that never happened
        if self.open.pop(r.id, None) is not None:
            self.stack.settle(r.usd, 0.0)
            if self.book is not None:
                self.book.tickets.pop(r.id, None)

    def hold(self, name: str, usd: float) -> None:       # set aside; spendable only by name
        if self.stack.reserve(usd) is not None:
            raise BudgetExhausted("run", usd)
        self.holds[name] = usd

    def remaining(self) -> float:                        # USD, the least over every level
        return self.stack.remaining()

    def child(self, usd: float) -> "RunBudget":          # a sub-task's share, carved out
        return RunBudget(self.stack.child(Level("subtask", usd)))

    @property
    def spent(self) -> float:
        return self.stack.levels[-1].spent


def admit_run(cfg: AgentConfig, stack: BudgetStack) -> RunBudget:
    run_budget = RunBudget(stack.child(run_allowance(cfg.budgets)))
    # Reserve the final-summary step up front (§72.6, option 2): a run that
    # spends its whole budget exploring must still be able to report.
    run_budget.hold("final_summary", estimate_summary_cost(cfg))
    return run_budget


class TicketBook:
    """What the gateway settles against: budget ticket -> (run budget, reservation)."""

    def __init__(self):
        self.tickets: dict[str, tuple[RunBudget, Reservation]] = {}

    def register(self, budget: "RunBudget", r: Reservation) -> str:
        self.tickets[r.id] = (budget, r)
        return r.id

    async def settle(self, ticket: str, actual) -> None:
        budget, r = self.tickets.pop(ticket)
        await budget.settle(r, float(actual))

    async def release(self, ticket: str) -> None:
        entry = self.tickets.pop(ticket, None)
        if entry:
            await entry[0].release(entry[1])


def platform_stack(*, platform_month: float = 300_000, tenant_day: float = 2_000,
                   product_day: float = 900) -> BudgetStack:
    return BudgetStack([Level("platform", platform_month), Level("tenant", tenant_day),
                        Level("product", product_day)])
