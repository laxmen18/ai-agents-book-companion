@dataclass
class SubQuestion:
    sq_id: str
    text: str
    counts_as_answer: str                # what evidence would settle it

@dataclass
class ResearchPlan:
    question: str
    sub_questions: list[SubQuestion]
    tier: DepthTier

    def open_questions(self, ev: "ResearchEvidence") -> list[SubQuestion]:
        return [q for q in self.sub_questions if ev.status_of(q) == "open"]

    def gaps(self, ev: "ResearchEvidence") -> list[SubQuestion]:
        """What the report must say it did not settle: open or abstained."""
        return [q for q in self.sub_questions if ev.status_of(q) != "answered"]

@dataclass
class ResearchEvidence(EvidenceState):
    sources_read: int = 0
    claims_by_source: list[int] = field(default_factory=list)  # per source, in order

    def status_of(self, q: SubQuestion) -> Literal["answered", "abstained", "open"]:
        """Section 80.2's coverage check, one sub-question at a time."""
    def new_claims_per_source(self, last: int) -> float:
        window = self.claims_by_source[-last:]
        return sum(window) / max(1, len(window))
    def weakest_supported(self, plan: ResearchPlan) -> list[SubQuestion]:
        """Answered sub-questions ordered by their weakest claim's support."""
    def supporting_spans(self, claim: Claim) -> list[Evidence]: ...
    def contradictions_for(self, claim: Claim) -> list[Evidence]: ...
    def material_contradictions(self) -> list[Claim]: ...
    def entities(self) -> set[str]:
        return self.known_entities
    def subset(self, claim_ids: list[str]) -> "ResearchEvidence": ...
    def cited_sources(self) -> list[str]: ...
