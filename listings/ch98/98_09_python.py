def holds(before: RunState, ev: Event, rs: RunState) -> None:
    assert not check_invariants(rs), (before.machine, ev.kind)      # §43.6
    if before.machine in TERMINAL:
        assert rs == before, "a finished run changed"               # terminal is absorbing
    assert spent(rs) >= spent(before), "spend went down"
    assert effect_keys(before) <= effect_keys(rs), "an effect was lost"


def test_invariants_hold():
    cfg = test_config()

    def play(example: list[int]) -> None:
        choices, rs = Choices(example), new_run_state(cfg)
        while choices:
            ev = choices.pick(possible_in(rs) + IMPOSSIBLE)         # late approvals, stale results
            before = rs
            rs, _ = transition(rs, ev, cfg)
            holds(before, ev, rs)

    forall(play, runs=500, max_len=60, seed="98.8")                 # §44.5
