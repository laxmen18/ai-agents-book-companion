@given(notes=st.lists(pin_notes(), max_size=40),
       compact_at=st.lists(st.integers(1, 200), max_size=5))
def test_constraints_survive_compaction(notes, compact_at):
    state = run_state_with_constraints(CONSTRAINTS)
    for step, note in enumerate(notes, 1):
        state = state.add_pin(note, step=step)
        ctx = assembler.assemble(state, BUDGET, force_compaction=step in compact_at)
        assert {p.item_id for p in ctx.pinned} >= CONSTRAINT_IDS
