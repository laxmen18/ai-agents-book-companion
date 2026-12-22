@dataclass(frozen=True)
class Candidate:
    subject: str            # 'user:u_331'
    kind: str               # fact | preference | state
    text: str               # short, self-contained, no pronouns
    source: str             # user_stated | extracted | system
    support: int            # distinct sessions implying it; section 28.5
    valid_until: float | None
    asserted_at: float      # when it was said, not when it was extracted
    evidence: list[str]     # message ids, for section 29.6's deletion
