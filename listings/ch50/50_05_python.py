def verify_citation(c: Citation, docs, deps) -> CiteVerdict:
    doc = docs.get(c.doc_id)
    if doc is None or doc.text[c.start:c.end] != c.quote:
        return CiteVerdict.NOT_FOUND
    entail = deps.nli.entails(premise=c.quote, hypothesis=c.claim)
    if entail < deps.cfg.entail_floor:
        return CiteVerdict.IRRELEVANT          # real quote, wrong claim
    return CiteVerdict.OK
