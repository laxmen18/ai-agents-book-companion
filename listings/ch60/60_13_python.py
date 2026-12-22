@pytest.mark.parametrize("fault", [
    Fault.kill_worker(at="mid_task"),
    Fault.kill_worker(at="after_effect_before_record"),
    Fault.kill_supervisor(at="mid_wave"),
    Fault.hang_worker(duration_s=600),
    Fault.fail_subtask(criticality="required"),
    Fault.fail_subtasks(criticality="optional", count=2),
])
def test_team_fault_tolerance(fault, team, ledger):
    with inject(fault):
        outcome = team.run(FIXTURE_TASK)
    assert outcome.status is not Status.SILENTLY_WRONG
    assert ledger.duplicate_effects() == []
    assert outcome.explains_itself()          # a reason, not just a status
