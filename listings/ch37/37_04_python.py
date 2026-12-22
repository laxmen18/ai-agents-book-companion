@dataclass(frozen=True)
class Finding:
    criterion_id: str
    verdict: Literal["pass", "fail", "cannot_determine"]
    location: str | None          # a quote from the draft, or a section name
    evidence: str | None          # what in the source contradicts it
    required_change: str | None   # imperative, specific, one change
