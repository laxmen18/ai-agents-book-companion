async function events(req: Request, runId: string, principal: Principal) {
  const run = await runs.getForPrincipal(runId, principal);   // authorisation first
  const after = Number(req.headers["last-event-id"] ?? req.query.after ?? 0);
  const stream = sseStream();
  for await (const ev of eventLog.tail(run.id, { afterSeq: after })) {
    stream.send({ id: String(ev.seq), event: ev.kind, data: toPublicEvent(ev) });
    if (isTerminal(ev)) break;
  }
  stream.end();
  return stream.response();
}
