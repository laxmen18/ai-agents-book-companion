def blast_radius(symbol: str, graph: SymbolGraph, max_depth: int = 3) -> Radius:
    """Transitive reverse dependencies, with the distance kept."""
    seen, frontier, layers = {symbol}, {symbol}, []
    for depth in range(max_depth):
        nxt = {c for s in frontier for c in graph.callers(s)} - seen
        if not nxt:
            break
        layers.append(nxt)
        seen |= nxt
        frontier = nxt
    return Radius(direct=layers[0] if layers else set(),
                  transitive=seen - {symbol},
                  crosses_module=any(module_of(s) != module_of(symbol)
                                     for s in seen),
                  public_api=any(graph.is_exported(s) for s in seen))
