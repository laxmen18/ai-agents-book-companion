def test_refund_requires_approval_and_resumes():
    far = Far()                                           # counts what was done
    app = build(far).compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t-test-1"}}
    out = app.invoke(START_STATE, cfg)
    assert out["__interrupt__"][0].value["action"] == "issue_refund"
    assert far.refunds == []                              # nothing before approval
    app.invoke(Command(resume="approve"), cfg)
    assert len(far.refunds) == 1                          # exactly one after

def test_what_is_before_the_interrupt_runs_again():
    far = Far()
    app = build(far, comment_first=True).compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t-test-2"}}
    app.invoke(START_STATE, cfg)                          # posts a comment, then pauses
    app.invoke(Command(resume="approve"), cfg)            # the node runs again, from the top
    assert far.comments == 2                              # and the comment with it
