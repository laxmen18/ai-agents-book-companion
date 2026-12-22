def derived_acl(sources: list[DocRef], acls: AclStore) -> frozenset[str]:
    if not sources:
        return frozenset({"*"})                          # derived from nothing restricted
    principal_sets = [acls.principals(s.doc_id) for s in sources]
    return frozenset.intersection(*principal_sets)

def deliver(answer: Answer, viewer: Principal, ctx: KnowledgeRun) -> Answer | Refusal:
    allowed = derived_acl(ctx.provenance.used_in(answer), ctx.acls)
    if "*" in allowed or viewer.intersects(allowed):
        return answer
    return Refusal("This answer used documents you don't have access to.",
                   regenerate=True)
