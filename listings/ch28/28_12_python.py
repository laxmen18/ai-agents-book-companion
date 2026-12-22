def score(m: MemoryRecord, q_sim: float, now: float) -> float:
    age_days = (now - m.asserted_at) / 86400
    recency = math.exp(-age_days / HALF_LIFE_DAYS[m.kind])   # per kind
    authority = {"user_stated": 1.0, "system": 0.9, "extracted": 0.7}[m.source]
    usage = math.log1p(m.use_count) / 4.0
    return (0.55 * q_sim + 0.20 * recency + 0.15 * authority
            + 0.10 * min(usage, 1.0)) * m.confidence
