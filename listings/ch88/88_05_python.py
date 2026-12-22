def test_refund_requires_approval_and_resumes():
    app = build_graph().compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t-test-1"}}
    out = app.invoke({"messages": [user("refund my damaged grinder")],
                      "ticket_id": "t1"}, cfg)
    assert pending_interrupt(app, cfg)["action"] == "issue_refund"
    assert fake_payments.refunds == []                    # nothing before approval
    app.invoke(Command(resume="approve"), cfg)
    assert len(fake_payments.refunds) == 1                # exactly one after

def test_pre_interrupt_code_is_idempotent():
    app = build_graph().compile(checkpointer=InMemorySaver())
    cfg = {"configurable": {"thread_id": "t-test-2"}}
    app.invoke(start_state(), cfg)
    for _ in range(3):                                    # resume repeatedly
        app.invoke(Command(resume="deny"), cfg)
    assert fake_tickets.comments_posted <= 1              # no duplicated side effects
