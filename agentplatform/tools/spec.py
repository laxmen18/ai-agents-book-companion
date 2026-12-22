"""spec.py: what the registry knows about a tool, and what a call returns (99.1).

`ToolSpec` holds no code: the handler is deployed as a sandbox image and the
spec points at it by digest. Every field is read by something: `effect` by
the policy engine and the kernel, `egress` by the proxy, `credentials` by the
broker, `sandbox` by the executor, `cost` by budgets, `cancellable` and
`compensation` by cancellation, `image` by deployment.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Literal

from durable import Effect                     # section 20.3

__all__ = ["Effect", "DeclaredEffect", "CostModel", "SandboxProfile", "CredentialNeed", "ReviewRecord",
           "ToolSpec", "ToolResult", "RunToolSet", "Output", "encode_definition"]


@dataclass(frozen=True)
class DeclaredEffect(Effect):
    """Section 20.3's effect, plus the arguments that name the resources a
    call touches (section 41.2.1). None: the tool has not said."""
    resource_args: tuple[str, ...] | None = None


@dataclass(frozen=True)
class CostModel:
    usd_per_call: Decimal = Decimal(0)        # some tools call paid APIs (section 98.4)


@dataclass(frozen=True)
class SandboxProfile:
    kind: Literal["light", "heavy"] = "light"  # gVisor container, or a microVM
    memory_mb: int = 256
    cpu: float = 0.5


@dataclass(frozen=True)
class CredentialNeed:
    system: str                                # "pagerduty", "github"
    scopes: tuple[str, ...]                    # the least the tool needs
    permission: str = ""                       # what the run's capability must hold for it


@dataclass(frozen=True)
class ReviewRecord:
    reviewer: str
    at: str                                    # ISO date
    against: str                               # the hash of what was reviewed
    notes: str = ""


@dataclass(frozen=True)
class ToolSpec:
    name: str                          # "runbooks.execute_step"; namespaced (§22.4)
    version: str                       # semantic: "2.3.0"
    description: str                   # a prompt (§21.2); reviewed like one
    input_schema: dict
    output_schema: dict
    effect: Effect                     # §20.3: read | write | destructive; plus
                                       #        the resources it declares (§41.2.1)
    permissions: frozenset[str]        # what a capability must hold to see it
    cost: CostModel                    # per call, for budgets (§98.4)
    max_duration_s: int
    cancellable: bool                  # §98.5.1
    compensation: str | None           # tool name that undoes it, if any
    sandbox: SandboxProfile            # §99.3: light | heavy; resource limits
    egress: frozenset[str]             # hosts it may reach, via the proxy
    credentials: tuple[CredentialNeed, ...]   # what the broker must grant (§101.2)
    idempotency: Literal["natural", "keyed", "none"]   # §24.3
    owner: str                         # team accountable for it
    status: Literal["dev", "review", "active", "deprecated", "retired"]
    image: str                         # sandbox image digest, pinned
    review: ReviewRecord | None        # who approved promotion, when, against what

    @property
    def major(self) -> str:
        return self.version.split(".")[0]

    @property
    def ref(self) -> str:
        return f"{self.name}@{self.version}"

    def resources(self, arguments: dict) -> frozenset[str] | None:
        """The resources a call touches, if the tool declares how (section 41.2.1):
        `resource_args` names the arguments that identify them."""
        keys = getattr(self.effect, "resource_args", None)
        if keys is None:
            return None
        return frozenset(f"{self.name.split('.')[0]}:{arguments.get(k)}" for k in keys)

    def frozen_hash(self) -> str:
        """What a review approves: name, description and schemas (section 99.5)."""
        return hashlib.sha256(json.dumps(
            [self.name, self.description, self.input_schema, self.output_schema],
            sort_keys=True).encode()).hexdigest()

    def replace(self, **kw) -> "ToolSpec":
        return dataclasses.replace(self, **kw)


@dataclass(frozen=True)
class Output:
    """A tool's output after validation: inline JSON, or a handle to a blob
    when it was too large to carry (section 30.5.3)."""
    value: Any = None
    handle: str | None = None
    size: int = 0
    preview: str = ""

    def text(self) -> str:
        if self.handle:
            return f"[output stored as {self.handle}, {self.size} bytes; preview: {self.preview}]"
        return self.value if isinstance(self.value, str) else json.dumps(self.value, sort_keys=True)


@dataclass(frozen=True)
class ToolResult:
    tool: str
    version: str
    ok: bool
    output: Output | None = None
    error_class: str | None = None             # section 24.1's classes
    message: str = ""
    retryable: bool = False
    redactions: tuple[str, ...] = ()
    policy_rule: str | None = None             # which rule allowed it (section 98.3.1)
    bundle_version: str | None = None
    call_id: str = ""
    idempotency_key: str | None = None
    in_doubt: bool = False                     # an effect that may or may not have happened

    @classmethod
    def ok_(cls, spec: ToolSpec, out: Output, *, redactions=()) -> "ToolResult":
        return cls(spec.name, spec.version, True, out, redactions=tuple(redactions))

    @classmethod
    def error(cls, spec: ToolSpec, error_class: str, message: str = "", *,
              retryable: bool = False) -> "ToolResult":
        in_doubt = error_class == "timeout" and spec.effect.klass != Effect.READ \
            and spec.idempotency == "none"
        return cls(spec.name, spec.version, False, None, error_class,
                   message or error_class, retryable, in_doubt=in_doubt)

    def with_policy(self, rule_id: str | None, bundle_version: str) -> "ToolResult":
        return dataclasses.replace(self, policy_rule=rule_id, bundle_version=bundle_version)

    def for_call(self, call_id: str) -> "ToolResult":
        return dataclasses.replace(self, call_id=call_id)

    @property
    def size(self) -> int:
        return self.output.size if self.output else len(self.message)

    def observation(self) -> str:
        """What the model reads."""
        if self.ok:
            return self.output.text() + (f"\n[{len(self.redactions)} value(s) redacted]"
                                         if self.redactions else "")
        return f"[{self.tool} failed: {self.error_class}] {self.message}"


# The printed code says ToolResult.ok(spec, out): a constructor on the class.
# On an instance, `ok` is the field (True or False), which shadows it.
ToolResult.ok = ToolResult.ok_                 # type: ignore[assignment]


@dataclass(frozen=True)
class RunToolSet:
    run_id: str
    pins: dict[str, str]                        # name -> exact version
    definitions: list[dict] = field(default_factory=list)


def encode_definition(t: ToolSpec) -> dict:
    """What the model is shown: name, description, input schema. Nothing else."""
    return {"name": t.name, "description": t.description, "parameters": t.input_schema}
