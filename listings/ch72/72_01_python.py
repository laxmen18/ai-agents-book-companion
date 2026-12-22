@dataclass(frozen=True)
class RunShape:
    steps: int
    prefix: int              # cacheable tokens
    growth: int              # tokens added per step
    out_per_step: int
    reasoning_per_step: int = 0
    tool_cost_per_step: float = 0.0

def run_cost(s: RunShape, price: Prices, cache_hit: float = 1.0) -> float:
    T = s.steps * s.prefix + s.growth * s.steps * (s.steps - 1) / 2
    N = s.prefix + s.growth * (s.steps - 1)
    cached = (T - N) * cache_hit
    full = T - cached
    return (full * price.inp + cached * price.cached
            + s.steps * (s.out_per_step + s.reasoning_per_step) * price.out
            + s.steps * s.tool_cost_per_step)

def architecture_cost(kind: str, base: RunShape, price: Prices, **kw) -> float:
    if kind == "react":
        return run_cost(base, price)
    if kind == "best_of_n":
        return kw["n"] * run_cost(base, price)
    if kind == "supervisor":
        workers = [replace(base, steps=kw["worker_steps"]) for _ in range(kw["workers"])]
        sup = replace(base, steps=kw["supervisor_steps"], growth=kw["summary_tokens"])
        return run_cost(sup, price) + sum(run_cost(w, price) for w in workers)
    raise ValueError(kind)
