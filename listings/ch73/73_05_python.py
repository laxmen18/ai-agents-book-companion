def cache_key(call: ToolCall, tools: ToolPlane, principal: Principal) -> str | None:
    if (tools.effect_class(call.name) != Effect.READ
            or VOLATILITY[call.name] == "live"):       # declared with the tool
        return None                                   # never cached
    scope = principal.acl_fingerprint()               # results differ by who asks
    key = f"{call.name}@{tools.version(call.name)}|{canonical_json(call.arguments)}|{scope}"
    return sha256(key.encode()).hexdigest()
