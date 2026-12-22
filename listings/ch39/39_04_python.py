def effectful_step(ctx: RunContext, call: ToolCall, store) -> str:
    # 1. INTENT. Written before anything touches the world.
    rec = EffectRecord(run_id=ctx.state.run_id, step=ctx.state.step,
                       tool=call.name, fingerprint=call_fingerprint(call),
                       idempotency_key=idempotency_key(ctx.state.run_id, call),
                       effect_class=ctx.tools.effect_class(call.name),
                       status="intent", at=time.time())
    ctx.state.effects.append(rec)
    store.checkpoint(ctx.state, ctx.lease)                   # write 1

    # 2. The effect itself, carrying the idempotency key.
    observation = ctx.tools.execute(call, ctx.capability,
                                    idempotency_key=rec.idempotency_key)

    # 3. OUTCOME, with the observation by reference, so that a batch
    #    interrupted after this point can hand the model the original result.
    rec.status = "ok" if not observation.startswith("ERROR") else "failed"
    rec.result_sha256 = BLOBS.put(observation)
    rec.finished_at = time.time()
    store.checkpoint(ctx.state, ctx.lease)                   # write 2
    return observation
