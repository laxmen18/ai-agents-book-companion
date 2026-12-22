class CredentialBroker:
    def __init__(self, issuer: TokenIssuer):
        self.issuer = issuer

    def token_for(self, run: RunContext, action: Action,
                  resource: Resource) -> ShortLivedToken:
        if not run.capability.permits(action, resource):    # section 23.2.2
            raise NotAuthorized(action, resource)
        return self.issuer.mint(
            subject=run.state.principal,        # the user, not the agent
            scope=scope_for(action, resource),  # e.g. "issues:write repo=X"
            ttl_s=300,
            audience=resource.service,
            run_id=run.state.run_id)            # audit: which run used it
