"""executor.py: sequential, single-process. About 45 lines.

The underscore-prefixed helpers (_call, _maybe_json) are three lines each
and live in the companion repository.
"""
import time
from typing import Any
from plan import Plan, REF


class Blocked(Exception):
    """A dependency failed, so this step cannot run."""


def _lookup(node: str, fieldname: str, results: dict[str, Any]) -> Any:
    if node not in results:
        raise Blocked(f"{node} did not produce a result")
    payload = results[node]
    if isinstance(payload, dict) and fieldname in payload:
        return payload[fieldname]
    return payload          # the tool returned text, not a mapping


def _resolve(v, results: dict[str, Any]):
    """Substitute ${node.field} references against completed results."""
    if isinstance(v, dict):
        return {k: _resolve(x, results) for k, x in v.items()}
    if isinstance(v, list):
        return [_resolve(x, results) for x in v]
    if not isinstance(v, str):
        return v
    whole = REF.fullmatch(v)
    if whole:               # a bare reference keeps its type
        return _lookup(whole.group(1), whole.group(2), results)
    return REF.sub(lambda m: str(_lookup(m.group(1), m.group(2), results)), v)


def execute(plan: Plan, registry, trace, budget) -> dict:
    results: dict[str, Any] = {}
    failed: set[str] = set()
    t_start = time.perf_counter()

    for i, step in enumerate(plan.steps, 1):
        if any(d in failed for d in step.depends_on):
            failed.add(step.id)                 # skipped, not attempted
            continue
        stop = budget.exceeded(steps=i - 1, input_tokens=0,
                               elapsed=time.perf_counter() - t_start)
        if stop:
            return {"results": results, "failed": failed, "stopped": stop}
        try:
            args = _resolve(step.args, results)
        except Blocked as exc:
            failed.add(step.id)
            results[step.id] = f"ERROR blocked: {exc}"
            continue

        t0 = time.perf_counter()
        observation = registry.execute(_call(step, args))
        trace.record(step=i, kind="tool", name=step.tool, started_at=t0,
                     duration_ms=(time.perf_counter() - t0) * 1000,
                     error=observation[:200]
                           if observation.startswith("ERROR") else None,
                     attributes={"step_id": step.id, "why": step.why})

        if observation.startswith("ERROR"):
            failed.add(step.id)
            results[step.id] = observation      # kept: the replanner reads it
        else:
            results[step.id] = _maybe_json(observation)

    return {"results": results, "failed": failed, "stopped": None}


# --- Not printed: the helpers the docstring promises. ---------------------
import json
from model import ToolCall


def _call(step, args) -> ToolCall:
    return ToolCall(id=f"plan-{step.id}", name=step.tool, arguments=args)


def _maybe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


def should_replan(step, observation, spend) -> str | None:
    if isinstance(observation, str) and observation.startswith("ERROR"):
        return f"step {step.id} failed"
    if step.expects and not _satisfies(observation, step.expects):
        return f"step {step.id} returned {_shape(observation)}, not {step.expects}"
    if spend.fraction_spent > 0.6 and spend.fraction_done < 0.4:
        return "on track to exhaust budget"
    return None


def _satisfies(observation, expects: str) -> bool:
    """`expects` is a small vocabulary: "one", "some", "none", "text", "list"."""
    lines = observation.splitlines() if isinstance(observation, str) else None
    match expects:
        case "one":
            return lines is not None and len(lines) == 1
        case "some":
            return bool(observation) and observation != "no matches"
        case "none":
            return observation in ("", "no matches", [], None)
        case "list":
            return isinstance(observation, list)
        case "text":
            return isinstance(observation, str)
    return True


def _shape(observation) -> str:
    if isinstance(observation, str):
        n = len(observation.splitlines())
        return "no matches" if observation == "no matches" else f"{n} lines"
    return type(observation).__name__
