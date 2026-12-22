def available_tools(reg: ToolRegistry, health: HealthView) -> list[dict]:
    return [d for d in reg.definitions()
            if health.breaker(d["name"]).state is not BreakerState.OPEN]
