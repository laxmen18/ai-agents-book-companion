@dataclass
class EvidenceState:
    question: str
    claims: dict[str, Claim]
    evidence: dict[str, Evidence]
    gaps: dict[str, Gap]
    known_entities: set[str]          # the bridge entities, section 49.1.1
    hops: int = 0
    hops_without_new_evidence: int = 0
    hops_without_gap_progress: int = 0

    @property
    def sufficient(self) -> bool:
        return not any(g.blocking for g in self.gaps.values())

    def blocking_contradiction(self) -> bool:
        """A claim the answer rests on is contested, and looking further has
        stopped changing that (section 49.7)."""
        return (self.hops_without_new_evidence >= 1 and
                any(c.status is ClaimStatus.CONTESTED for c in self.claims.values()))
