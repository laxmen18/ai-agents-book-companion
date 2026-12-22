// edge.ts: the run API's edge (section 103.1), TypeScript as the front-end team's stack.
//
// The edge authenticates, takes the principal from authentication and never from
// the body, makes submission idempotent (a retried request gets the same run), and
// lets a short run answer inline. Everything else is the run service's, over an
// internal call. Standard library only: `tsc --strict` checks it, and
// tests/test_ch103.py runs it under Node against a stand-in run service.

export type Json = null | boolean | number | string | Json[] | { [k: string]: Json };

export interface Request {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: any;
}

export interface Response {
  status: number;
  body: any;
  headers?: Record<string, string>;
}

export interface PrincipalAssertion {
  id: string;
  signed(): string; // the edge's signature over the principal, for the run service
}

export class ProblemError extends Error {
  constructor(public problem: { type: string; status: number; retry_after?: number }) {
    super(problem.type);
  }
}

export function json(status: number, body: any): Response {
  return { status, body, headers: { "content-type": "application/json" } };
}

type Handler = (req: Request, p: PrincipalAssertion) => Promise<Response>;
const routes = new Map<string, Handler>();

export function route(method: string, path: string, handler: Handler): void {
  routes.set(`${method} ${path}`, handler);
}

// -- authentication: the principal comes from the session, never the body ----------
export interface Authenticator {
  principalFrom(headers: Record<string, string>): PrincipalAssertion | null;
}

export async function handle(req: Request, auth: Authenticator): Promise<Response> {
  const p = auth.principalFrom(req.headers);
  if (!p) return json(401, { type: "unauthenticated", status: 401 });
  const h = routes.get(`${req.method} ${req.path}`);
  if (!h) return json(404, { type: "not-found", status: 404 });
  try {
    return await h(req, p);
  } catch (e) {
    if (e instanceof ProblemError) {
      const headers: Record<string, string> = { "content-type": "application/problem+json" };
      if (e.problem.retry_after !== undefined) {
        headers["retry-after"] = String(e.problem.retry_after);
      }
      return { status: e.problem.status, body: e.problem, headers };
    }
    if (e instanceof ValidationError) return json(400, { type: "invalid-request", status: 400,
                                                         detail: e.message });
    throw e;
  }
}

// -- validation -----------------------------------------------------------------------
export class ValidationError extends Error {}

export interface SubmitBody {
  agent: string;
  input: Record<string, Json>;
  trigger?: { kind: string; untrusted: boolean };
  webhook?: string;
  wait_s?: number;
}

export function validateSubmit(body: any): SubmitBody {
  if (typeof body !== "object" || body === null) throw new ValidationError("body must be an object");
  if ("principal" in body || "user" in body) {
    throw new ValidationError("the principal comes from authentication, not the body (section 101.1.1)");
  }
  if (typeof body.agent !== "string" || !body.agent) throw new ValidationError("agent is required");
  if (typeof body.input !== "object" || body.input === null) throw new ValidationError("input is required");
  if (body.wait_s !== undefined && (typeof body.wait_s !== "number" || body.wait_s < 0)) {
    throw new ValidationError("wait_s must be a non-negative number");
  }
  return body as SubmitBody;
}

// -- idempotency (section 77.3) -----------------------------------------------------------
interface Remembered { fingerprint: string; response: Response; }
const idempotent = new Map<string, Remembered | Promise<Response>>();

export async function submit(req: Request, p: PrincipalAssertion,
                             create: () => Promise<any>): Promise<Response> {
  const key = req.headers["idempotency-key"];
  if (!key) return json(202, await create());
  const scoped = `${p.id}:${key}`; // keys are per principal
  const fingerprint = JSON.stringify(req.body);
  const seen = idempotent.get(scoped);
  if (seen instanceof Promise) return seen; // the same request, still in flight
  if (seen) {
    if (seen.fingerprint !== fingerprint) {
      return json(422, { type: "idempotency-key-reused", status: 422 });
    }
    return seen.response;
  }
  const work = (async () => json(202, await create()))();
  idempotent.set(scoped, work);
  try {
    const response = await work;
    idempotent.set(scoped, { fingerprint, response });
    return response;
  } catch (e) {
    idempotent.delete(scoped); // a refusal is not remembered: the client may retry later
    throw e;
  }
}

// -- the internal call and the run store's view --------------------------------------------
export interface RunService {
  create(req: { agent: string; input: any; principal: string; trigger: any; webhook?: string })
    : Promise<{ ok: boolean; run?: any; problem?: any }>;
}

export interface Runs {
  waitForTerminal(id: string, seconds: number): Promise<any | null>;
}

export let runService: RunService;
export let runs: Runs;

export function install(service: RunService, store: Runs): void {
  runService = service;
  runs = store;
}

export function publicRun(r: any): any {
  return { id: r.id, status: r.status, result: r.result ?? null };
}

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
