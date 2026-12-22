def quote_then_answer(q: str, passages, deps) -> Answer:
    spans = deps.model.extract(EXTRACT, q, passages)
    verified = [s for s in spans if s.span in passages[s.doc_id].text]
    if len(verified) < len(spans):
        deps.metrics.inc("extraction.non_verbatim", len(spans) - len(verified))
    if not verified:
        return Answer.abstain("no passage bears on the question")
    return deps.model.answer_from_spans(q, verified)
