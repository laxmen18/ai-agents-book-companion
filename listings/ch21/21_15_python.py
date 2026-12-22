Tool(
    name="search_customers",
    description=(
        "Find customers by name, email, or company. Fuzzy matching, so a "
        "partial name works. Returns up to `limit` customers, each with "
        "customer_id, name, email, plan, and created date.\n"
        "Does NOT return order history; use list_orders with a customer_id.\n"
        'Example: search_customers(query="acme corp", limit=5)'
    ),
    schema={
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 2, "maxLength": 120,
                      "description": "Name, email, or company. Not an id."},
            "plan": {"type": "string",
                     "enum": ["free", "pro", "enterprise"]},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50,
                      "default": 10},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
    handler=_search_customers,
    permissions=frozenset({"customers:read"}),
    cost=CostModel(p50_ms=90, p99_ms=600, dollars_per_call=0.0),
    effect=Effect(klass=Effect.READ, idempotent_with_key=True,
                  requires_approval=False, trust=Trust.UNTRUSTED),
)
