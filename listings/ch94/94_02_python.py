@dataclass
class MessageStats:
    week: str
    pair: tuple[str, str]                 # (sender_role, receiver_role)
    n: int
    median_tokens: float
    vocab_size: int                       # distinct tokens in free-text fields
    novel_terms: int                      # terms absent from the baseline vocabulary
    unresolved_refs: float                # share of messages citing context the
                                          # receiver's input did not contain
    auditor_readable: float               # share rated readable by a sampled judge

def drift_alerts(history: list[MessageStats], baseline: MessageStats,
                 policy: DriftPolicy) -> list[str]:
    now = history[-1]
    alerts = []
    if now.novel_terms > policy.max_novel_terms:
        alerts.append(f"{now.pair}: {now.novel_terms} coined terms this week")
    if now.unresolved_refs > baseline.unresolved_refs + policy.ref_tolerance:
        alerts.append(f"{now.pair}: messages lean on context the reader lacks")
    if now.auditor_readable < policy.min_readable:
        alerts.append(f"{now.pair}: readability {now.auditor_readable:.0%} below floor")
    return alerts
