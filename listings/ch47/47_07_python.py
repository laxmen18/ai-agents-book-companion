def evaluate(retriever, cases: list[RetrievalCase], k: int = 10) -> Report:
    rows = []
    for case in cases:
        got = [c.doc_id for c in retriever.search(case.query, k=k)]
        hits = set(got) & case.relevant_doc_ids
        rows.append(Row(
            case=case,
            recall=len(hits) / max(len(case.relevant_doc_ids), 1),
            ndcg=ndcg(got, case.relevant_doc_ids, k),
            first_hit=next((i for i, d in enumerate(got)
                            if d in case.relevant_doc_ids), None),
            distinct_docs=len(set(got)),
        ))
    return Report(rows)                 # slices by query_type and by source
