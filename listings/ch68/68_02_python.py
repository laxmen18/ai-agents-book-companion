@dataclass(frozen=True)
class EvalTask:
    task_id: str                  # content hash of everything below
    input: dict                   # user message(s), attachments, initial context
    env_spec: EnvSpec             # which environment, which fixture, which seed policy
    checks: tuple[CheckRef, ...]  # scorer names + parameters; see section 68.6
    tags: tuple[str, ...]         # capability, customer segment, source
    difficulty: str | None        # set by stratification, section 68.3.3
    provenance: Provenance        # handwritten / mined(trace_id) / synthesised(model)
    expected: dict | None         # reference outcome where one exists

@dataclass(frozen=True)
class SuiteManifest:
    name: str                     # "support-core"
    version: str                  # "2026-09"
    task_ids: tuple[str, ...]
    held_out: frozenset[str]      # never used for tuning, section 66.4
