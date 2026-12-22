// run-api.ts: the run resource over HTTP.
import { createServer } from "node:http";
import { randomUUID, createHash } from "node:crypto";

type Handler = (req: ApiRequest, p: Principal) => Promise<ApiResponse>;
const routes: Array<[string, RegExp, Handler]> = [];
const route = (m: string, path: string, h: Handler) =>
  routes.push([m, new RegExp("^" + path.replace(/:(\w+)/g, "(?<$1>[^/]+)") + "$"), h]);

route("POST", "/v1/runs", async (req, p) => {
  const body = validateSubmit(req.body);                    // schema check, 400 on failure
  const est = await estimator.estimate(body.agent, body.input);
  const verdict = await admission.check(p.tenant, est);     // section 77.7
  if (!verdict.ok) return problem(verdict.status, verdict.type, verdict.detail,
                                  { "retry-after": verdict.retryAfter });
  const res = await submit(req, p);                          // section 77.3
  if (res.status === 202 && body.wait_s) {
    const done = await runs.waitForTerminal(res.body.id, Math.min(body.wait_s, 30));
    if (done) return json(200, publicRun(done));
  }
  return res;
});

route("GET", "/v1/runs/:id", async (req, p) =>
  json(200, publicRun(await runs.getForPrincipal(req.params.id, p))));

route("GET", "/v1/runs/:id/events", async (req, p) =>
  events(req, req.params.id, p));                            // section 77.4

route("POST", "/v1/runs/:id/cancel", async (req, p) => {
  const run = await runs.getForPrincipal(req.params.id, p);
  if (isTerminal(run.status)) return json(409, publicRun(run));
  await steering.send(run.id, { kind: "stop", from_user: p.id, at: Date.now() });
  const inFlight = await runs.inFlightEffects(run.id);       // tier-three calls, 41.4
  return json(202, { status: "cancelling", in_flight: inFlight.map(publicEffect) });
});

route("POST", "/v1/runs/:id/input", async (req, p) => {
  const run = await runs.getForPrincipal(req.params.id, p);
  if (run.status !== "needs_input") return problem(409, "not-waiting");
  if (req.body.request_id !== run.needs?.request_id)
    return problem(409, "stale-input", "This question has been superseded.");
  await inputs.deliver(run.id, req.body, p);                 // resumes at checkpoint
  return json(202, publicRun(await runs.get(run.id)));
});

function publicRun(r: InternalRun): Run {
  return {
    id: r.id, status: r.status, created_at: r.createdAt, updated_at: r.updatedAt,
    agent: r.agent, release: r.release, input: r.input,
    progress: r.progress, needs: r.needs && publicNeeds(r.needs),
    result: r.result, error: r.error, usage: r.usage,
    effects: r.effects.map(publicEffect),                    // always present
    links: links(r),
  } as Run;
}

createServer(async (raw, out) => {
  const req = await parse(raw);
  const principal = await authenticate(req);                 // 401 if absent
  const match = routes.find(([m, re]) => m === req.method && re.test(req.path));
  if (!match) return send(out, problem(404, "not-found"));
  req.params = req.path.match(match[1])!.groups ?? {};
  try { send(out, await match[2](req, principal)); }
  catch (e) { send(out, toProblem(e)); }                     // never leak internals
}).listen(8080);
