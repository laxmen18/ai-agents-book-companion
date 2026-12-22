def authorize(principal: Principal, action: Action, resource: Resource,
              deps) -> Decision:
    # The agent's own identity never appears here. Authority is the
    # requesting principal's, attenuated by the capability they minted.
    if not deps.acl.allows(principal, action, resource):
        return Decision.deny("principal lacks permission")
    if not principal.capability.permits(action, resource):
        return Decision.deny("capability does not cover this")
    return Decision.allow()
