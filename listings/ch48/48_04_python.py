@dataclass
class RetrievalContext:
    """What a retrieval tool may know about the run it is serving. The tool
    plane builds one per run from the run's state (section 39.2) and hands
    it to every retrieval call; the tool never sees the run itself."""
    principal: Principal                    # whose permissions filter the results
    seen_chunks: set[str]                   # returned already, earlier in this run
    recent_turns: list[Message]             # for rewriting a follow-up (48.3.1)
    budget: RetrievalBudget                 # how many retrievals this run has left
    notes: list[str] = field(default_factory=list)

    def note(self, text: str) -> None:      # shown to the model at its next step
        self.notes.append(text)


def search(self, query: str, k: int, ctx: RetrievalContext) -> str:
    hits = self.retriever.search(query, k=k * 2, acl=ctx.principal.groups)
    fresh = [h for h in hits if h.chunk_id not in ctx.seen_chunks][:k]
    ctx.seen_chunks.update(h.chunk_id for h in fresh)
    if not fresh and hits:
        return ("All results for this query were already returned earlier "
                "in this run. Try a different aspect of the question.")
    return render(fresh, searched=self.corpus_size)
