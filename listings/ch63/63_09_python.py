def capture_score(doc_id: str, window: RetrievalLog) -> float:
    clusters = {q.cluster for q in window.queries_where_top1(doc_id)}
    age_days = window.doc_age_days(doc_id)
    return len(clusters) / max(1.0, math.log1p(age_days))   # new AND broad

def ingest_alerts(new_docs: list[str], log: RetrievalLog) -> list[Alert]:
    return [Alert.retrieval_capture(d, s) for d in new_docs
            if (s := capture_score(d, log)) > CAPTURE_THRESHOLD]
