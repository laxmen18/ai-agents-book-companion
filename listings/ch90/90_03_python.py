def curate(op: OpenApiOperation, override: ToolOverride) -> ToolSpec:
    return ToolSpec(
        name=override.name,                              # "list_customer_orders"
        description=override.description,               # written for a model
        parameters=narrow(op.parameters, keep=override.params,
                          defaults=override.defaults),   # hide what the model need not set
        effect=override.effect,                          # not in the OpenAPI description
        idempotency=override.idempotency,
        handler=http_handler(op, auth=override.auth_scope,
                             paginate=override.paginate))
