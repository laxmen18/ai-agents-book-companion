async def create(req: CreateRequest, deps: Deps) -> Admission:
    principal = deps.identity.verify(req.principal)             # signed by the edge
    product = deps.configs.product(req.agent)
    if await deps.killswitch.product_halted(product.name):
        return Admission.refused("product-halted", status=503)
    release = deps.rollouts.release_for(product.name, principal)   # canary or current
    cfg = deps.configs.load(product.name, release)
    estimate = deps.estimator.run_cost(cfg, req.input)             # §72.6.1
    verdict = await deps.budgets.admit(product.tenant, product.name, estimate)
    if not verdict.ok:                                             # §98.4: at admission
        return Admission.refused(verdict.problem_type, status=429,
                                 retry_after=verdict.resets_at)
    run = RunSpec.new(product=product.name, tenant=product.tenant, release=release,
                      principal=principal.id, input=req.input,
                      trigger=deps.triggers.classify(req.trigger),  # untrusted? (§99.4)
                      budget=admit_run(cfg, verdict.stack))         # §98.4 hold included
    token = deps.identity.sign_run_token(run)                      # §101.1.1
    await deps.store.create_and_enqueue(run, token,                # one transaction
                                        cls=cfg.claim_class, webhook=req.webhook)
    deps.changes.note_run_started(run.id, release)                 # per-config metrics
    return Admission.accepted(run.public())
