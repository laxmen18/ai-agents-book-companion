async def propose_memory(self, cand: MemoryCandidate, ctx: CallContext) -> None:
    await self.queue.put(cand.with_context(ctx))            # asynchronous; never blocks

async def process_candidate(cand: MemoryCandidate, deps) -> WriteOutcome:
    ns = deps.namespaces[cand.product]                      # per-product namespace
    if ns.kind == "none":
        return WriteOutcome.rejected("product has no long-term memory")
    if not cand.provenance.clean:                           # §92.4: the run read
        return WriteOutcome.rejected("untrusted provenance")  # untrusted content
    if deps.sensitivity.blocked(cand.text):                 # §29.6: never stored
        return WriteOutcome.rejected("blocked category")
    if ns.kind == "semantic" and not cand.stated_by_principal:
        return WriteOutcome.rejected("not stated by the user")   # §29.1: precision
    existing = await deps.store.similar(ns, cand, k=5)
    action = resolve(cand, existing)                        # §29.3: add, update,
    if action.kind == "conflict_unresolvable":              # supersede, or conflict
        return await deps.review.queue(cand, existing)      # a person decides
    if ns.kind == "procedural":
        return await deps.skills.draft(cand)                # §92.5.2: draft, not active
    return await deps.store.apply(ns, action, cand)
