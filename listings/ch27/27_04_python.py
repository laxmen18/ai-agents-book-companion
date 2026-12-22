ID_RE = re.compile(r"\b[a-z]{2,6}_[A-Za-z0-9]{6,}\b")

def extract_pinned(msgs: list[Message]) -> PinnedFacts:
    """Runs BEFORE summarisation. These are appended to a pinned block that
    is never itself re-summarised (section 27.3.3)."""
    ids = {m for msg in msgs for m in ID_RE.findall(msg.content or "")}
    return PinnedFacts(identifiers=sorted(ids),
                       decisions=collect_decisions(msgs),
                       commitments=collect_commitments(msgs),
                       open_errors=collect_unresolved(msgs))
