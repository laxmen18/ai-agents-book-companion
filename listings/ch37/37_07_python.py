REPAIR_PROMPT = """Here is a draft and a list of specific failures found in it.

Make exactly the changes required to address each failure. Do not change
anything else. Do not improve the wording of passages that were not named.
Do not add content that was not requested.

For each failure, output the change you made. If a failure cannot be
addressed from the available information, say so and leave that part alone."""


def repair(draft: str, failures: list[Finding], source: str) -> str:
    out = ask(REPAIR_PROMPT, draft=draft, source=source,
              failures=[f.render() for f in failures],
              temperature=0.0).message.content
    fixed = parse_draft(out)
    # Enforce targeting: anything changed outside the named locations is a
    # violation of the contract, and a wholesale rewrite is the failure mode
    # this whole section exists to prevent.
    drift = changed_outside(draft, fixed, [f.location for f in failures])
    if drift > MAX_INCIDENTAL_CHANGE:
        raise RepairDrift(drift, expected_locations=[f.location for f in failures])
    return fixed
