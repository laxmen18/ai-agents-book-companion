"""evalh.model: tasks, suites, runs, scores. Everything here is immutable."""
from __future__ import annotations
import hashlib, json
from dataclasses import dataclass, field, asdict
from typing import Literal

def content_hash(obj) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]

@dataclass(frozen=True)
class EnvSpec:
    kind: str                           # "support_world", "repo_container", ...
    fixture: str                        # URI of the fixture
    faults: tuple[tuple[str, int], ...] = ()   # (tool, call_index) that fail

@dataclass(frozen=True)
class CheckRef:
    scorer: str
    params: tuple[tuple[str, str], ...] = ()

@dataclass(frozen=True)
class EvalTask:
    input: dict
    env_spec: EnvSpec
    checks: tuple[CheckRef, ...]
    primary: str                        # name of the primary scorer
    tags: tuple[str, ...] = ()
    provenance: str = "handwritten"
    expected: dict | None = None
    difficulty: str | None = None       # derived; excluded from the id

    @property
    def task_id(self) -> str:
        d = asdict(self)
        d.pop("difficulty")
        return content_hash(d)

    @property
    def check_names(self) -> set[str]:
        return {c.scorer for c in self.checks}

@dataclass(frozen=True)
class SuiteManifest:
    name: str
    version: str
    task_ids: tuple[str, ...]
    held_out: frozenset[str] = frozenset()

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"

@dataclass(frozen=True)
class AgentConfig:
    prompt_ver: str
    model: str
    tools_ver: str
    policy_ver: str
    harness_ver: str

    @property
    def config_id(self) -> str:
        return content_hash(asdict(self))

Status = Literal["completed", "agent_error", "timeout", "infra_error"]

@dataclass(frozen=True)
class Job:
    batch_id: str
    task: EvalTask
    config: AgentConfig
    seed: int
    mode: Literal["live", "replay"] = "live"

    @property
    def run_id(self) -> str:
        return content_hash([self.batch_id, self.task.task_id,
                             self.config.config_id, self.seed])

@dataclass
class RunRecord:
    run_id: str
    batch_id: str
    suite: str
    task_id: str
    seed: int
    config_id: str
    mode: str
    status: Status
    attempt: int
    started_at: float
    wall_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    tool_cost_usd: float = 0.0
    trace_uri: str | None = None
    snapshot_uri: str | None = None
    error: str | None = None

@dataclass(frozen=True)
class Score:
    scorer: str
    version: int
    value: float | None
    passed: bool | None
    is_gate: bool
    detail: dict = field(default_factory=dict)
