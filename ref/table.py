"""table.py: section 19.6's report format, for two harness reports.

The book prints the format, not this code.
"""
from __future__ import annotations


def _money(x) -> str:
    return "n/a" if x is None else f"${x:.3f}"


def _change(a, b) -> str:
    if not a or b is None:
        return ""
    return f"{(b - a) / a:+.0%}"


def _signed(x) -> str:
    return "0" if x == 0 else f"{x:+g}"


def render(a: dict, b: dict, *, order: list[str], runs_per_task: int, date: str,
           model: str, version: str = "harness v1") -> str:
    """`a` and `b` are harness.report() dicts; `order` is the task order."""
    W = 78
    overlap = not (a["interval"][1] < b["interval"][0] or
                   b["interval"][1] < a["interval"][0])
    fail_a = a["runs"] - sum(a["per_task"].values())
    fail_b = b["runs"] - sum(b["per_task"].values())

    def interval(r):
        return f"{r['success_rate']:.2f} [{r['interval'][0]:.2f}, {r['interval'][1]:.2f}]"

    def line(label, x, y, d=""):
        return f"{label:<17}{x:>20}{y:>24}{d:>14}"

    rows = [
        f"{version} | {len(order)} tasks x {runs_per_task} runs | {date} | model {model}",
        "=" * W,
        line("", a["label"], b["label"], "delta"),
        "-" * W,
        line("success rate", interval(a), interval(b),
             f"{b['success_rate'] - a['success_rate']:+.2f}" + ("" if overlap else "  *")),
        line("median steps", f"{a['median_steps']:g}", f"{b['median_steps']:g}",
             _signed(b["median_steps"] - a["median_steps"])),
        line("cost per run", _money(a["cost_per_run"]), _money(b["cost_per_run"]),
             _change(a["cost_per_run"], b["cost_per_run"])),
        line("cost per success", _money(a["cost_per_success"]),
             _money(b["cost_per_success"]),
             _change(a["cost_per_success"], b["cost_per_success"])),
        line("failures", f"{fail_a}/{a['runs']}", f"{fail_b}/{b['runs']}"),
        line("crashes", str(a["crashes"]), str(b["crashes"])),
        "-" * W,
        f"per task, successes out of {runs_per_task}:",
    ]
    for i, name in enumerate(order, 1):
        va, vb = a["per_task"].get(name, 0), b["per_task"].get(name, 0)
        flag = "   <-- regression" if vb < va else ""
        rows.append(f"{i:>4} {name:<16}{va:>16}{vb:>24}{_signed(vb - va):>14}{flag}")
    rows.append("-" * W)
    if not overlap:
        rows.append("* the two intervals do not overlap")
    return "\n".join(rows)
