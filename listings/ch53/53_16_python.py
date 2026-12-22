@dataclass
class Investigation:
    symptom: str                     # what we observed, verbatim
    hypotheses: list[Hypothesis]
    eliminated: list[Hypothesis]
    confirmed: Hypothesis | None

@dataclass
class Hypothesis:
    claim: str                       # "REGION_TIERS is missing the EU-WEST key"
    predicts: str                    # "printing REGION_TIERS will not contain it"
    how_to_test: str                 # the exact command or instrumentation
    cost: float
