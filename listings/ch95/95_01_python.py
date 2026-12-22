@dataclass
class ReviewItem:
    step: int
    action: ToolCall
    effect_class: str              # read_only, reversible, irreversible, external
    blast_radius: float            # §63's estimate: how much it could affect
    anomaly: float                 # monitor score (§95.4.1), 0 to 1
    novelty: float                 # unlike anything in this agent's history, 0 to 1
    minutes_to_review: float

def expected_harm(it: ReviewItem, w: Weights) -> float:
    base = w.effect[it.effect_class] * it.blast_radius
    return base * (1 + w.anomaly * it.anomaly + w.novelty * it.novelty)

def allocate_review(items: list[ReviewItem], budget_minutes: float,
                    w: Weights, floor: float) -> list[ReviewItem]:
    must = [it for it in items if it.effect_class == "irreversible"]    # always reviewed
    rest = sorted((it for it in items if it not in must),
                  key=lambda it: expected_harm(it, w) / it.minutes_to_review,
                  reverse=True)
    chosen, spent = list(must), sum(it.minutes_to_review for it in must)
    for it in rest:
        if spent + it.minutes_to_review > budget_minutes:
            continue
        chosen.append(it)
        spent += it.minutes_to_review
    # a small random sample of the remainder, so the ranking itself can be audited
    remainder = [it for it in rest if it not in chosen]
    chosen += random.sample(remainder, k=min(len(remainder), max(1, int(floor * len(rest)))))
    return chosen
