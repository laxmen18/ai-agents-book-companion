def answer_from_spans(q: str, spans: list[VerifiedSpan], deps) -> Answer:
    numbered = "\n".join(f"[{i}] ({s.doc_id}) {s.span}"
                          for i, s in enumerate(spans, 1))
    out = deps.model.generate(ANSWER_FROM_SPANS, question=q, spans=numbered)
    # Every sentence must carry at least one [n]; the parse enforces it.
    claims = parse_claims_with_refs(out)
    unsupported = [c for c in claims if not c.refs]
    if unsupported:
        deps.metrics.inc("answer.unreferenced_claim", len(unsupported))
        return deps.model.regenerate_with_feedback(q, numbered, unsupported)
    return Answer(text=out, citations=[spans[r - 1].to_citation(c)
                                       for c in claims for r in c.refs])
