def tools_for(established: set[str], registry) -> list[Tool]:
    """`established` is what the runtime has verified so far in this run. The
    runtime sets it from tool results; the model cannot write to it."""
    available = registry.by_namespace("support")
    if "eligibility_verified" in established:
        available += [registry["create_refund"]]     # unreachable before
    if "identity_confirmed" in established:
        available += registry.by_namespace("account")
    return sorted(available, key=lambda t: t.name)
