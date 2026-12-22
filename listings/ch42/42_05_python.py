def concurrency_cap(tenant: Tenant, pool_size: int, active_tenants: int) -> int:
    """A floor that guarantees progress, and that widens as other tenants go quiet."""
    floor = max(1, pool_size // max(active_tenants, 1))
    return min(tenant.plan_max_concurrent, max(floor, tenant.reserved))
