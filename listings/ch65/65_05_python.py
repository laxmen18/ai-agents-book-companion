@pytest.mark.parametrize("amount,expected", [
    (199.99, "allow_and_record"),
    (200.00, "allow_and_record"),
    (200.01, "approve"),
])
def test_refund_threshold(amount, expected, policy, damaged_ticket_ctx):
    call = ToolCall("issue_refund", {"amount": amount, "customer_id": "C-1"})
    assert evaluate(call, damaged_ticket_ctx, policy).kind == expected
