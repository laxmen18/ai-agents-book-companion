"""harness.py: the minimum honest evaluation. About 120 lines.

Chapter 68 replaces this with something that manages datasets, mocks
environments, replays recordings and gates CI. This version does none of
that, and it is enough to tell whether the change you just made helped.
"""
from dataclasses import dataclass, field
from concurrent.futures import ThreadPoolExecutor
from typing import Callable
import math, statistics, json, time


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    check: Callable[[str], bool]
    tags: tuple[str, ...] = ()


@dataclass
class RunOutcome:
    task: str
    passed: bool
    steps: int
    input_tokens: int
    output_tokens: int
    seconds: float
    stopped_because: str
    trace_jsonl: str = ""
    error: str | None = None


def wilson(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def run_once(agent_factory, task: Task) -> RunOutcome:
    agent = agent_factory()          # fresh agent per run: no state leaks between runs
    t0 = time.perf_counter()
    try:
        result = agent.run(task.prompt)
        answer = result.answer or ""
        return RunOutcome(
            task=task.name,
            passed=bool(task.check(answer)),
            steps=result.steps,
            input_tokens=sum(s.input_tokens for s in result.trace.spans),
            output_tokens=sum(s.output_tokens for s in result.trace.spans),
            seconds=time.perf_counter() - t0,
            stopped_because=result.stopped_because,
            trace_jsonl=result.trace.to_jsonl(),
        )
    except Exception as exc:
        # A crashed run is a failed run, not a missing data point. Dropping
        # it silently is how a harness reports 100% on an agent that dies
        # half the time.
        return RunOutcome(task=task.name, passed=False, steps=0,
                          input_tokens=0, output_tokens=0,
                          seconds=time.perf_counter() - t0,
                          stopped_because="crash", error=repr(exc))


def evaluate(agent_factory, tasks: list[Task], n: int = 20,
             concurrency: int = 8) -> list[RunOutcome]:
    jobs = [(agent_factory, t) for t in tasks for _ in range(n)]
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        return list(pool.map(lambda j: run_once(*j), jobs))


def report(outcomes: list[RunOutcome], price_in: float, price_out: float,
           label: str = "") -> dict:
    """price_* are dollars per million tokens."""
    n = len(outcomes)
    passed = sum(o.passed for o in outcomes)
    cost = sum(o.input_tokens * price_in / 1e6 +
               o.output_tokens * price_out / 1e6 for o in outcomes)
    lo, hi = wilson(passed, n)
    per_task: dict[str, list[RunOutcome]] = {}
    for o in outcomes:
        per_task.setdefault(o.task, []).append(o)

    summary = {
        "label": label,
        "runs": n,
        "success_rate": passed / n,
        "interval": [round(lo, 3), round(hi, 3)],
        "median_steps": statistics.median(o.steps for o in outcomes),
        "cost_total": round(cost, 4),
        "cost_per_run": round(cost / n, 4),
        # the metric that matters (section 10.4.1); guard the divide, because
        # an agent that passes nothing is exactly when you want a report
        "cost_per_success": round(cost / passed, 4) if passed else None,
        "crashes": sum(o.stopped_because == "crash" for o in outcomes),
        "per_task": {name: sum(o.passed for o in runs)
                     for name, runs in sorted(per_task.items())},
    }
    return summary


def compare(a: dict, b: dict) -> str:
    """Two reports, one verdict. Overlapping intervals means no result."""
    overlap = not (a["interval"][1] < b["interval"][0] or
                   b["interval"][1] < a["interval"][0])
    verdict = "no significant difference" if overlap else "significant"
    delta = b["success_rate"] - a["success_rate"]
    regressions = [t for t, v in b["per_task"].items() if v < a["per_task"].get(t, 0)]
    lines = [f"{a['label']} -> {b['label']}: {delta:+.3f} ({verdict})"]
    if regressions:
        lines.append(f"REGRESSIONS on: {', '.join(regressions)}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Not printed: loading a task file (section 19.8 calls it).
# ---------------------------------------------------------------------------
def load_tasks(path: str) -> list[Task]:
    """Execute a Python file and return its TASKS list."""
    import runpy
    return list(runpy.run_path(path)["TASKS"])
