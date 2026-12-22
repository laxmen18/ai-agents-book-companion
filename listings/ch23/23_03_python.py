LIMITS = {"create_refund": [Limit("amount_cents", maximum=50_000),
                            Limit("amount_cents", maximum=500_000,
                                  requires_approval=True)]}
