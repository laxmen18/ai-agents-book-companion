results = await execute_step(ctx, calls, scope)    # in the order of `calls`
messages.extend(r.as_message() for r in results)
