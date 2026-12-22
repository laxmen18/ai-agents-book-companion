def hybrid_hop(question: str, ev: EvidenceState, deps) -> list[Chunk]:
    seeds = deps.retriever.search(question, k=5)                 # find entities
    entities = {e for c in seeds for e in deps.ner.entities(c.text)}
    resolved = deps.graph.resolve(entities)                      # the hard part
    expanded = deps.graph.neighbours(resolved, max_hops=2,
                                     relations=deps.cfg.useful_relations)
    return seeds + deps.retriever.search_by_entity(expanded, k=5)
