def reliable(deps, rel: Reliability, fallback=None):
    """Chapter 39's Deps with the tool plane, the gateway and the kernel
    wrapped. Everything else, the worker loop included, is unchanged."""
    tools = GuardedPlane(deps.tools, rel)
    gateway = ReliableGateway(deps.gateway, rel, fallback, registry=tools.registry,
                              store=deps.store)
    return replace(deps, tools=tools, gateway=gateway,
                   cfg=replace(deps.cfg, reliability=rel))
