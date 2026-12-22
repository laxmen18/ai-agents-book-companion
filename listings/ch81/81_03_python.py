def guarded_execute(sql: str, user: User, wh: Warehouse, limits: Limits) -> QueryResult:
    tree = parse(sql, dialect=wh.dialect)                  # raises on invalid SQL
    if not is_single_select(tree):
        raise GuardError("only single SELECT statements are allowed")
    tables = referenced_tables(tree)
    denied = [t for t in tables if not wh.can_read(user, t)]
    if denied:
        raise GuardError(f"no access to: {', '.join(denied)}")
    plan = wh.dry_run(sql, as_user=user)
    cost = plan.bytes_processed / 1e12 * wh.usd_per_tb
    if cost > limits.max_usd_per_query:
        raise GuardError(
            f"would scan {plan.bytes_processed/1e12:.1f} TB (~${cost:.2f}); "
            f"limit ${limits.max_usd_per_query:.2f}; "
            f"partition columns: {', '.join(plan.partition_hints) or 'none'}")
    return wh.execute(sql, as_user=user, role="agent_readonly",
                      timeout_s=limits.timeout_s, max_rows=limits.max_rows)
