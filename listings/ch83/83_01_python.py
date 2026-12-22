@dataclass
class KnowledgeRun:
    principal: Principal          # set at authentication, never by the model
    acls: AclStore                # who may see each document, now
    provenance: Provenance        # every document whose content entered the run
    audit: AuditLog

class RetrievalTool:
    name = "search_knowledge"

    def __init__(self, index: SearchIndex, authz: AuthzService):
        self.index, self.authz = index, authz   # ACLs in the index; live checks

    def __call__(self, query: str, filters: dict, ctx: KnowledgeRun) -> list[Hit]:
        principal = ctx.principal                       # from the authenticated run
        hits = self.index.search(query, filters=filters,
                                 principals=principal.effective_groups())
        live = self.authz.filter_live(principal, [h.doc_id for h in hits])
        dropped = [h for h in hits if h.doc_id not in live]
        if dropped:
            ctx.audit.acl_disagreement(principal, [h.doc_id for h in dropped])
        kept = [h for h in hits if h.doc_id in live]
        ctx.provenance.record(kept)                     # feeds the derived ACL
        return kept
