@dataclass
class Skill:
    name: str
    applies_when: str            # a description used for retrieval and for the scope check
    body: str                    # instructions, or code for a sandboxed pure function
    kind: Literal["instructions", "code"]
    examples: list[str]          # run_ids where it was used successfully
    counterexamples: list[str]   # run_ids where it was retrieved and did not help
    status: Literal["draft", "trial", "active", "retired"]
    author: Literal["agent", "person"]
    config_id: str               # agent version it was learned under
    version: int

def promote(skill: Skill, evidence: SkillEvidence, policy: SkillPolicy) -> Skill:
    """Move a skill one step along draft -> trial -> active, or retire it."""
    if skill.status == "draft":
        if not evidence.provenance_clean or evidence.distinct_tasks < policy.min_tasks:
            return skill                                  # stays a draft
        return replace(skill, status="trial")             # retrievable for a fraction
    if skill.status == "trial":                           # of matching runs (an A/B)
        lift = evidence.success_with - evidence.success_without
        if evidence.trial_runs < policy.min_trial_runs:
            return skill
        if lift.lower_bound <= 0:                         # §67.9: an interval, not a
            return replace(skill, status="retired")       # point estimate
        if skill.author == "agent" and not evidence.reviewed_by_person:
            return skill                                  # waits for review
        return replace(skill, status="active")
    if skill.status == "active" and evidence.recent_harm_rate > policy.max_harm:
        return replace(skill, status="retired")
    return skill
