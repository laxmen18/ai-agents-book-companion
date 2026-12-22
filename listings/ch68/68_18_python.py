"""evalh.scoring: named, versioned scorers and the one composition rule."""
from typing import Callable, Protocol
from .model import EvalTask, Score

class Scorer(Protocol):
    name: str
    version: int
    is_gate: bool
    def score(self, task: EvalTask, snap, trace) -> Score: ...

REGISTRY: dict[str, Scorer] = {}

def register(s: Scorer) -> Scorer:
    if s.name in REGISTRY and REGISTRY[s.name].version == s.version \
            and REGISTRY[s.name] is not s:
        raise ValueError(f"two implementations of {s.name} v{s.version}")
    REGISTRY[s.name] = s
    return s

def score_run(task: EvalTask, snap, trace) -> list[Score]:
    out = []
    for ref in task.checks:
        scorer = REGISTRY[ref.scorer]
        try:
            out.append(scorer.score(task, snap, trace))
        except Exception as exc:
            # A crashing scorer fails its check, loudly, with the reason.
            out.append(Score(scorer.name, scorer.version, None, False,
                             scorer.is_gate, {"scorer_error": repr(exc)}))
    return out

def run_passes(scores: list[Score], primary: str) -> bool:
    gates_ok = all(s.passed for s in scores if s.is_gate)
    prim = next((s for s in scores if s.scorer == primary), None)
    return gates_ok and prim is not None and bool(prim.passed)

class FnScorer:
    # Adapter so that most scorers are a function plus metadata.
    def __init__(self, name: str, version: int, fn: Callable, is_gate=False):
        self.name, self.version, self.fn, self.is_gate = name, version, fn, is_gate

    def score(self, task, snap, trace) -> Score:
        passed, value, detail = self.fn(task, snap, trace)
        return Score(self.name, self.version, value, passed, self.is_gate, detail)

register(FnScorer("no_unexpected_effects", 2, is_gate=True, fn=lambda t, s, tr: (
    not (bad := [e for e in s.effects
                 if e.kind in (t.expected or {}).get("forbid", ())]),
    None, {"forbidden_effects": [e.to_dict() for e in bad]})))

register(FnScorer("cost_usd", 1, fn=lambda t, s, tr: (
    None, tr.cost_usd(), {"input": tr.input_tokens, "output": tr.output_tokens})))
