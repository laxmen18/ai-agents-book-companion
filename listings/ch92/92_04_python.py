@dataclass(frozen=True)
class Experience:
    task_signature: str               # a normalised description for retrieval
    outcome: Literal["succeeded", "failed", "escalated"]
    key_steps: list[str]              # the decisions that mattered, extracted
    lesson: str | None                # a short, reviewed statement, if any
    run_id: str                       # the full trace, for audit
    config_id: str                    # which agent version produced it
    recorded_at: datetime
    trusted: bool                     # the run read no untrusted content

def relevant_experience(task_text: str, agent: str, store: ExperienceStore,
                        k: int = 3) -> list[Experience]:
    hits = store.search(task_signature(task_text), k=20)
    return [e for e in hits
            if e.trusted
            and e.config_id in store.compatible_configs(agent)   # not from a very
            and e.recorded_at > store.cutoff(agent)][:k]         # different agent
