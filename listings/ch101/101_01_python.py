class Broker:
    def __init__(self, capabilities: CapabilityService, grants: GrantStore,
                 issuer: TokenIssuer):
        self.capabilities, self.grants, self.issuer = capabilities, grants, issuer

    async def grant(self, principal: str, tool: ToolSpec, run_id: str,
                    ttl_s: int) -> CredentialGrant:
        """Called by the kernel. Returns a handle, never a secret."""
        cap = await self.capabilities.current(run_id)            # §99.4, re-checked
        needs = tool.credentials                                  # declared (§99.1)
        if not all(cap.permits(n.permission) for n in needs):
            raise NotAuthorized(tool.name)
        handle = secrets.token_urlsafe(32)
        await self.grants.put(handle, GrantRecord(
            principal=principal, run_id=run_id, tool=tool.name,
            tool_version=tool.version, needs=needs,
            audience=tool.image,                 # only this image may redeem it
            expires_at=now() + ttl_s, redeemed=False))
        return CredentialGrant(handle=handle, expires_at=now() + ttl_s)

    async def redeem(self, handle: str, attestation: SandboxAttestation) -> Credentials:
        """Called by the supervisor inside the sandbox, once."""
        g = await self.grants.take(handle)                       # atomic; single use
        if g is None or g.redeemed or g.expires_at < now():
            raise InvalidGrant()
        if attestation.image_digest != g.audience or attestation.run_id != g.run_id:
            raise InvalidGrant()                                  # wrong sandbox
        return await self.issuer.mint_all(
            subject=g.principal, actor=f"run:{g.run_id}", needs=g.needs,
            ttl_s=min(300, g.remaining_s()))
