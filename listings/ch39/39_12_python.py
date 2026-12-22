# Under a durable-execution runtime, this function survives a crash.
def migrate_customer(ctx, customer_id: str):
    snapshot = ctx.activity(snapshot_tables, tables=["billing_v2"])
    rows = ctx.activity(read_rows, customer_id=customer_id)
    for batch in chunk(rows, 50):
        ctx.activity(convert_batch, batch=batch)          # recorded per call
    ctx.sleep(days=1)                                     # survives the process
    return ctx.activity(reconcile, customer_id=customer_id)
