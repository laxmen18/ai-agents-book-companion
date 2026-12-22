REFUND = Tool(
    name="refund_order",
    description=(
        "Issue a refund against a completed order. Amount is in cents and "
        "may not exceed the order total minus refunds already issued. "
        "Does NOT cancel a subscription; use cancel_subscription for that. "
        "Returns the refund id and the new refunded_total_cents."
    ),
    schema={
        "type": "object",
        "properties": {
            "order_id": {"type": "string", "pattern": "^ord_[a-z0-9]{12}$"},
            "amount_cents": {"type": "integer", "minimum": 1},
            "reason": {"type": "string", "enum": list(REFUND_REASONS)},
        },
        "required": ["order_id", "amount_cents", "reason"],
        "additionalProperties": False,
    },
    handler=_refund,
    permissions=frozenset({"billing:write"}),
    cost=CostModel(p50_ms=340, p99_ms=2100, dollars_per_call=0.0),
    effect=Effect(klass=Effect.DESTRUCTIVE,
                  idempotent_with_key=True,
                  requires_approval=True,
                  trust=Trust.TRUSTED),
)
