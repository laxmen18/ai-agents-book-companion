class ContextAssembler:
    def __init__(self, segments: list[Segment], scorer: Scorer,
                 compressors: dict[str, Compressor], budget_fn):
        self.segments = segments
        self.scorer, self.compressors = scorer, compressors
        self.budget_fn = budget_fn

    def assemble(self, state: RunState, window: int) -> AssembledContext:
        budget = self.budget_fn(state.step, window, RESERVE)
        rendered: dict[str, str] = {}
        tokens: dict[str, int] = {}
        dropped: list[tuple[str, str]] = []

        for seg in self.segments:
            cap = budget.segments[seg.name]
            pool = seg.candidates(state)

            # 1. Compress before selecting: compression changes density,
            #    and selecting first would pick the wrong items.
            comp = self.compressors.get(seg.name)
            if comp:
                pool = [comp(c, cap // 4) if c.tokens > cap // 4 else c
                        for c in pool]

            # 2. Select under this segment's cap.
            if seg.stability in ("static", "session"):
                chosen = pool                       # never selected over
            else:
                chosen = select_greedy(
                    pool, cap,
                    lambda c, selected: self.scorer(c, selected=selected,
                                                    state=state))
                chosen_ids = {c.id for c in chosen}
                dropped += [(c.id, "below budget or density")
                            for c in pool if c.id not in chosen_ids]

            rendered[seg.name] = seg.render(chosen)
            tokens[seg.name] = count_tokens(rendered[seg.name])

        assembled = AssembledContext(
            messages=self._to_messages(rendered), segment_tokens=tokens,
            prefix_hash=sha12("".join(rendered[s.name] for s in self.segments
                                      if s.stability in ("static", "session"))),
            dropped=dropped)
        assert_fits(assembled, budget)              # section 30.2.3
        return assembled
