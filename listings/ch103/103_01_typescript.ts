route("POST", "/v1/runs", async (req, p) => {
  const body = validateSubmit(req.body);
  const res = await submit(req, p, async () => {           // idempotency (§77.3)
    const admitted = await runService.create({               // internal RPC to Python
      agent: body.agent, input: body.input, principal: p.signed(),
      trigger: body.trigger ?? { kind: "api", untrusted: false },
      webhook: body.webhook,
    });
    if (!admitted.ok) throw new ProblemError(admitted.problem);   // budget, halted
    return admitted.run;
  });
  if (res.status === 202 && body.wait_s) {                   // short runs: wait inline
    const done = await runs.waitForTerminal(res.body.id, Math.min(body.wait_s, 30));
    if (done) return json(200, publicRun(done));
  }
  return res;
});
