@dataclass(frozen=True)
class Route:
    hint: str
    chain: tuple[str, ...]           # model ids, primary first
    on_exhausted: Literal["error", "pause"]
    pause_hints: frozenset[str]      # hints that pause instead of falling back
    deadline_s: float                # overall, across retries and fallbacks

def resolve(route: Route, catalogue: Catalogue, health: ProviderHealth,
            evals: EvalRecords, product: str) -> list[ModelEntry]:
    usable = []
    for i, model_id in enumerate(route.chain):
        entry = catalogue[model_id]
        if i > 0 and not evals.passed(product, model_id):
            continue                                  # never an unevaluated fallback
        if health.circuit_open(entry.provider, entry.provider_model):
            continue                                  # §43.4
        usable.append(entry)
    if usable and usable[0].id != route.chain[0] and route.hint in route.pause_hints:
        raise PauseRequested(reason="primary unavailable; product prefers to wait")
    return usable
