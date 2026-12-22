def serve(query, principal, deps) -> list[Chunk]:
    candidates = deps.index.search(query, acl=principal.groups)   # pre-filter
    live = deps.authz.filter_live(principal, [c.doc_id for c in candidates])
    return [c for c in candidates if c.doc_id in live]            # rare, cheap
