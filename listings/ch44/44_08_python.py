def check(self) -> None:
    store = self.store
    state = load(store, "r")

    # 1. Terminal states are absorbing.
    if self.final is not None:
        assert state == self.final, "a finished run changed"
    elif state.status in FINISHED:
        self.final = state

    # 2. Spend never decreases.
    spent = (state.budget_spent.input_tokens, state.budget_spent.output_tokens)
    assert spent[0] >= self.spent[0] and spent[1] >= self.spent[1], "spend went down"
    self.spent = spent

    # 3. The effect ledger is append-only: a settled row never changes or vanishes.
    rows = {r.idempotency_key: (r.tool, r.step, r.status, r.result_sha256)
            for r in store.effects("r")}
    for key, row in self.settled.items():
        assert rows.get(key) == row, f"a settled effect changed: {row} -> {rows.get(key)}"
    self.settled.update({k: v for k, v in rows.items() if v[2] == "ok"})

    # 4. The invariants of section 43.6 always hold.
    assert check_invariants(state) == [], check_invariants(state)

    # 5. Replay is deterministic and total: the log folds to the loaded state.
    assert audit(store, "r"), "the log and the loaded state disagree"

    # 6. A checkpoint round-trips exactly.
    store.put_snapshot(state)
    assert load(store, "r") == state, "a snapshot did not round-trip"

    # 7. The far side and the ledger agree: nothing was done twice, and
    #    nothing that was done is recorded as not having happened.
    done = Counter(self.world.applied)
    assert not [k for k, n in done.items() if n > 1], f"done twice: {done.most_common(1)}"
    for (tool, key), _ in done.items():
        assert rows.get(key, ("", 0, "intent", None))[2] != "failed", \
            f"{tool} happened and the ledger says it failed"

    # 8. The far side never sees arguments its schema forbids.
    assert not self.sent_invalid, f"reached the handler: {self.sent_invalid[0]}"
