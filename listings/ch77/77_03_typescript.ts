async function submit(req: SubmitRequest, principal: Principal): Promise<Response> {
  const key = req.headers["idempotency-key"];
  if (!key) return problem(400, "idempotency-key-required");
  const fingerprint = sha256(canonicalJson(req.body));

  const existing = await db.idempotency.get(principal.id, key);
  if (existing) {
    if (existing.fingerprint !== fingerprint)
      return problem(422, "idempotency-key-reused",
                     "This key was used for a different request.");
    return json(200, await runs.get(existing.runId));      // same run, not a new one
  }
  const run = await runs.create(req.body, principal);       // admission, section 77.7
  const inserted = await db.idempotency.insertIfAbsent(
      principal.id, key, { runId: run.id, fingerprint, expiresAt: days(7) });
  if (!inserted) {                                          // lost a race with a retry
    await runs.discard(run.id);
    const winner = await db.idempotency.get(principal.id, key);
    return json(200, await runs.get(winner!.runId));
  }
  await queue.enqueue(run.id);
  return json(202, run);
}
