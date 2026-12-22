@dataclass
class ToolProposal:
    name: str
    description: str
    source_code: str
    tests: list[TestCase]              # written by the agent, reviewed separately
    derived_from_runs: list[str]       # the runs whose repeated sub-task it captures
    provenance_clean: bool             # none of those runs read untrusted content

def admit(proposal: ToolProposal, sandbox, reviewers) -> Admission:
    if not proposal.provenance_clean:
        return Admission.rejected("derived from runs that read untrusted content")
    static = static_checks(proposal.source_code)          # no network, no fs writes,
    if static.violations:                                  # no dynamic eval, no imports
        return Admission.rejected(static.violations)      # outside an allowlist
    results = sandbox.run_tests(proposal.source_code, proposal.tests + held_out_tests(proposal))
    if not results.all_passed:
        return Admission.rejected(results.failures)
    review = reviewers.request(proposal, results)          # a person, every time
    if not review.approved:
        return Admission.rejected(review.reason)
    return Admission.accepted(scope="read_only",            # effects: none, by default
                              library="team", version=1)
