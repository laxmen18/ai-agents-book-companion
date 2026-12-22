@dataclass(frozen=True)
class Capability:
    run_id: str
    principal: Principal
    tools: frozenset[str]
    resources: frozenset[str]          # e.g. {"customer:cus_881"}
    limits: dict[str, Limit]
    expires_at: float

    def narrow(self, *, tools: set[str] | None = None,
               resources: set[str] | None = None,
               ttl: float | None = None) -> "Capability":
        """Delegation may only shrink. There is no widen()."""
        return replace(
            self,
            tools=self.tools & (tools if tools is not None else self.tools),
            resources=(self.resources
                       & (resources if resources is not None else self.resources)),
            expires_at=min(self.expires_at,
                           time.time() + ttl if ttl else self.expires_at),
        )

    def permits(self, tool: str, resource: str) -> bool:
        return (time.time() < self.expires_at and tool in self.tools
                and resource in self.resources)

    def child_env(self) -> dict[str, str]:
        """All that a sandboxed handler learns about who called it."""
        return {"RUN_ID": self.run_id, "CAP_EXPIRES_AT": str(self.expires_at)}
