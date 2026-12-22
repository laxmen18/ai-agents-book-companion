def absorb(self, query: str, gap: Gap, hits: list[Chunk], deps) -> int:
    added = 0
    for h in hits:
        # 1. Exact and near duplicate rejection, across ALL hops.
        if self._duplicate(h):
            continue
        ev = Evidence(ev_id=new_id(), chunk_id=h.chunk_id, doc_id=h.doc_id,
                      text=h.text, source=h.source, found_by=query,
                      hop=self.hops, relevance=h.score)
        # 2. Link to claims: which open claims does this bear on?
        for claim_id, stance in deps.linker.link(ev, self.claims):
            if stance is Stance.SUPPORTS:
                ev.supports.add(claim_id)
                self.claims[claim_id].supported_by.add(ev.ev_id)
            else:
                ev.contradicts.add(claim_id)
        # 3. Harvest bridge entities for the next query (section 49.1.1).
        self.known_entities |= deps.ner.entities(ev.text)
        self.evidence[ev.ev_id] = ev
        added += 1

    # 4. Re-score claims and close gaps that are now covered.
    before_open = sum(1 for g in self.gaps.values() if g.blocking)
    self._rescore_claims(deps)
    self._close_covered_gaps()
    after_open = sum(1 for g in self.gaps.values() if g.blocking)

    # 5. Update the termination counters.
    self.hops += 1
    self.hops_without_new_evidence = (
        0 if added else self.hops_without_new_evidence + 1)
    self.hops_without_gap_progress = (
        0 if after_open < before_open else self.hops_without_gap_progress + 1)
    gap.attempts += 1
    gap.queries_tried.append(query)
    return added
