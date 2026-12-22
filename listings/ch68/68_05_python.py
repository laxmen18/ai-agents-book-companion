def synthesise(gap: CoverageGap, gen: Model, n: int) -> list[DraftTask]:
    prompt = SYNTH_PROMPT.format(
        capability=gap.capability,
        examples=gap.real_examples[:3],       # anchor on real phrasing
        messiness="include typos, missing details, or two requests in one")
    drafts = [parse_draft(gen.complete(prompt, seed=i)) for i in range(n)]
    drafts = [d for d in drafts if d and not near_duplicate(d, gap.existing)]
    for d in drafts:
        d.provenance = Provenance.synthesised(gen.name, gap.capability)
    return drafts                              # all go to the review queue
