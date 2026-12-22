def verify(action: Action, expect: str, before: Observation,
           after: Observation, ctx) -> Verification:
    if after.signature == before.signature:
        return Verification.no_effect()                    # panel 2, free

    diff = observe_diff(before, after)
    verdict = ctx.model.check(VERIFY_PROMPT, expectation=expect, diff=diff)
    if verdict.satisfied:
        return Verification.ok(diff)
    return Verification.unexpected(diff, verdict.what_happened_instead)
