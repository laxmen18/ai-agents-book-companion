REFUND = Tool(
    ...,
    effect=Effect(klass=Effect.DESTRUCTIVE, idempotent_with_key=True, ...),
    # The companion that makes an ambiguous failure recoverable.
    verify=lambda args: refunds_api.find(order_id=args["order_id"],
                                         amount_cents=args["amount_cents"],
                                         within_seconds=120),
)
