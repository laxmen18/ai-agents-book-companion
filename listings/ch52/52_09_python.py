def build_map(graph: SymbolGraph, task: Task | None, budget: int) -> str:
    scores = pagerank(graph.reference_edges())          # who is depended upon
    for sym, s in scores.items():
        scores[sym] = (s
                       * recency_weight(graph.last_modified(sym))
                       * (task_affinity(sym, task) if task else 1.0))
    out, spent = [], 0
    for path, syms in group_by_file(rank(scores)):
        entry = render_file_entry(path, syms[:8])       # signatures only
        if spent + tokens(entry) > budget:
            break
        out.append(entry); spent += tokens(entry)
    return "\n".join(out)
