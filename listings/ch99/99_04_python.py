def mint_capability(principal: Principal, product: ProductScope,
                    run: RunSpec, idp: IdentityProvider) -> Capability:
    user_perms = idp.permissions(principal, at=now())      # current, not cached
    scope = product.untrusted_scope if run.trigger.untrusted else product.scope
    perms = user_perms & scope & run.requested_permissions
    return Capability(principal=principal.id, permissions=frozenset(perms),
                      budget=run.budget, depth=run.depth,
                      expires_at=now() + product.capability_ttl_s)
