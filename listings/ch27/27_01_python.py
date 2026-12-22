def assert_invariants(msgs: list[Message], original_task: str) -> None:
    assert msgs[0].role == "system"                         # 1
    assert any(original_task in (m.content or "") for m in msgs)   # 2
    open_calls = {c.id for m in msgs for c in (m.tool_calls or [])}
    results = {m.tool_call_id for m in msgs if m.role == "tool"}
    assert open_calls == results, f"orphaned: {open_calls ^ results}"  # 3
