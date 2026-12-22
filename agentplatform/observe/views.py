"""views.py: dashboards, paging, trace mining and online checks (102.2 to 102.6).

The two dashboard queries of section 102.2 as functions over the span store
and the usage ledger (the printed SQL is a columnar store's dialect); the
paging table of 102.2.1; the weekly mining of production traces into
evaluation candidates (102.4); and the canary comparison that decides a
rollback (102.6).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass
from statistics import mean


def success_by_window(spans: list[dict], *, bucket_s: float = 900) -> dict:
    """Query 1: success, escalation and failure rates per 15 minutes, product, release."""
    acc = defaultdict(lambda: [0, 0, 0, 0])
    for s in spans:
        if s["kind"] != "run" or s.get("ended_at") is None:
            continue
        key = (s["ended_at"] - s["ended_at"] % bucket_s, s["product"], s["config_id"])
        a = acc[key]
        a[0] += s["outcome"] == "answered"
        a[1] += s["outcome"] == "escalated"
        a[2] += s["outcome"] in ("failed", "budget_exhausted")
        a[3] += 1
    return {k: {"success": a[0] / a[3], "escalated": a[1] / a[3], "failed": a[2] / a[3],
                "runs": a[3]} for k, a in acc.items()}


def cost_per_success(spans: list[dict], usage: list) -> dict:
    """Query 2: model spend over answered runs, per product and release. A
    failed run's cost counts against the successes: that is the point (72.7)."""
    runs = {s["run_id"]: s for s in spans if s["kind"] == "run"}
    cost = defaultdict(float)
    for u in usage:
        if u.run_id in runs:
            r = runs[u.run_id]
            cost[(r["product"], r["config_id"])] += float(u.cost_usd)
    wins = defaultdict(int)
    for r in runs.values():
        wins[(r["product"], r["config_id"])] += r["outcome"] == "answered"
    return {k: (cost[k] / wins[k] if wins[k] else math.inf) for k in cost}


@dataclass(frozen=True)
class PageRule:
    metric: str
    threshold: float
    for_minutes: int
    who: str


PAGING = [   # section 102.2.1: the platform team pages for the platform, products for products
    PageRule("platform_overhead_p95_ms", 150, 15, "platform on-call"),
    PageRule("run_api_error_rate", 0.01, 5, "platform on-call"),
    PageRule("audit_write_failures", 0, 1, "platform on-call and security"),
    PageRule("success_rate_drop_points", 10, 30, "product on-call"),
    PageRule("cost_per_success_ratio", 2.0, 60, "product owner (ticket, not a page)"),
]


def pages(metrics: dict[str, list[float]]) -> list[str]:
    """Which rules fire: the metric above threshold for its whole window
    (one value a minute, newest last)."""
    out = []
    for r in PAGING:
        series = metrics.get(r.metric, [])
        window = series[-r.for_minutes:]
        if len(window) == r.for_minutes and all(v > r.threshold for v in window):
            out.append(f"{r.metric} -> {r.who}")
    return out


# -- 102.4: production traces into evaluation candidates -------------------------------------------
_WS = re.compile(r"\s+")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def scrub(text: str) -> str:
    return EMAIL.sub("[email]", text)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_]+", text.lower()))


def mine(runs: list[dict], existing_goals: list[str], *, per_week: int = 50) -> list[dict]:
    """Failures, escalations, low ratings and overrides become candidates, a
    near-duplicate of an existing task or of another candidate does not, and
    every candidate goes to a person for a label before it is a task."""
    interesting = [r for r in runs if r["outcome"] in ("failed", "escalated", "budget_exhausted")
                   or r.get("rating", 5) <= 2 or r.get("overridden")]
    seen = [_words(g) for g in existing_goals]
    out = []
    for r in sorted(interesting, key=lambda r: r["run_id"]):
        w = _words(r["goal"])
        if any(len(w & s) / max(len(w | s), 1) >= 0.7 for s in seen):
            continue
        seen.append(w)
        out.append({"source_run": r["run_id"], "goal": scrub(r["goal"]),
                    "why": r["outcome"] if r["outcome"] != "answered" else "low rating",
                    "status": "needs_label"})
        if len(out) >= per_week:
            break
    return out


# -- 102.6: a canary, compared online ------------------------------------------------------------------
@dataclass(frozen=True)
class CanaryVerdict:
    rollback: bool
    reasons: tuple[str, ...]


def compare_canary(baseline: list[dict], canary: list[dict], *, min_runs: int = 200,
                   success_drop: float = 0.05, cost_ratio: float = 1.3,
                   latency_ratio: float = 1.5) -> CanaryVerdict | None:
    """None until the canary has enough runs to say anything."""
    if len(canary) < min_runs:
        return None
    rate = lambda rs: mean(r["outcome"] == "answered" for r in rs)
    p95 = lambda rs: sorted(r["duration_s"] for r in rs)[int(0.95 * (len(rs) - 1))]
    cost = lambda rs: mean(r["cost_usd"] for r in rs)
    se = math.sqrt(rate(baseline) * (1 - rate(baseline)) / len(baseline)
                   + rate(canary) * (1 - rate(canary)) / len(canary))
    reasons = []
    if rate(baseline) - rate(canary) > max(success_drop, 2 * se):
        reasons.append(f"success {rate(canary):.2f} against {rate(baseline):.2f}")
    if cost(canary) > cost_ratio * cost(baseline):
        reasons.append(f"cost per run x{cost(canary) / cost(baseline):.2f}")
    if p95(canary) > latency_ratio * p95(baseline):
        reasons.append(f"p95 duration x{p95(canary) / p95(baseline):.2f}")
    return CanaryVerdict(bool(reasons), tuple(reasons))
