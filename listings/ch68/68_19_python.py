"""evalh.runner: run jobs concurrently, isolated, under budget, flakes separated."""
import asyncio, random, time, traceback
from .model import Job, RunRecord, SuiteManifest
from .scoring import score_run

class InfraError(Exception):
    """Raised by environments and the harness itself; never by the agent."""

class Runner:
    def __init__(self, store, blobs, envs, agent_factory, limiter,
                 env_slots: dict[str, int], budget_usd: float,
                 max_infra_retries: int = 2, run_timeout_s: float = 900):
        self.store, self.blobs, self.envs = store, blobs, envs
        self.agent_factory, self.limiter = agent_factory, limiter
        self.slots = {k: asyncio.Semaphore(n) for k, n in env_slots.items()}
        self.budget_usd, self.spent_usd = budget_usd, 0.0
        self.max_infra_retries, self.run_timeout_s = max_infra_retries, run_timeout_s

    async def run_batch(self, jobs: list[Job], suite: SuiteManifest,
                        concurrency: int = 64, estimate_usd: float | None = None):
        done = self.store.finished_run_ids(jobs[0].batch_id) if jobs else set()
        todo = [j for j in jobs if j.run_id not in done]          # resumable
        random.Random(0).shuffle(todo)                             # spread drift
        gate = asyncio.Semaphore(concurrency)
        half, finished, stop_reason = len(todo) // 2, 0, None

        async def one(job):
            nonlocal finished, stop_reason
            async with gate:
                if stop_reason:
                    return                                         # drain quietly
                if self.spent_usd >= self.budget_usd:
                    stop_reason = f"budget: spent ${self.spent_usd:.2f}"
                    return
                await self._run_with_retries(job, suite)
                finished += 1
                if estimate_usd and finished == half and \
                        self.spent_usd > 0.75 * estimate_usd:       # 1.5x burn at 50%
                    stop_reason = "burn: spend running 50% ahead of estimate"

        await asyncio.gather(*(one(j) for j in todo))
        return {"planned": len(todo), "completed": finished,
                "skipped": len(done), "stopped": stop_reason,
                "spent_usd": round(self.spent_usd, 2)}

    async def _run_with_retries(self, job: Job, suite: SuiteManifest):
        for attempt in range(1, self.max_infra_retries + 2):
            rec = await self._run_one(job, suite, attempt)
            self.store.put_run(rec)
            if rec.status != "infra_error":
                return rec
            await asyncio.sleep(min(30, 2 ** attempt) + random.random())
        return rec

    async def _run_one(self, job: Job, suite: SuiteManifest, attempt: int):
        spec = job.task.env_spec
        rec = RunRecord(run_id=job.run_id, batch_id=job.batch_id,
                        suite=suite.ref, task_id=job.task.task_id,
                        seed=job.seed, config_id=job.config.config_id,
                        mode=job.mode, status="infra_error", attempt=attempt,
                        started_at=time.time())
        env = self.envs[spec.kind]
        async with self.slots.get(spec.kind, asyncio.Semaphore(10**6)):
            try:
                handle = await asyncio.to_thread(env.setup, spec, job.seed)
            except Exception as exc:
                rec.error = f"setup: {exc!r}"
                return rec
            try:
                agent = self.agent_factory(job.config, env.tools(handle),
                                           mode=job.mode, seed=job.seed,
                                           limiter=self.limiter)
                t0 = time.monotonic()
                try:
                    result = await asyncio.wait_for(
                        agent.run(job.task.input), timeout=self.run_timeout_s)
                    rec.status = "completed"
                except asyncio.TimeoutError:
                    result = agent.partial_result()
                    rec.status = "timeout"
                except InfraError as exc:
                    rec.error = f"infra: {exc!r}"
                    return rec
                except Exception:
                    result = agent.partial_result()
                    rec.status = "agent_error"
                    rec.error = traceback.format_exc(limit=5)
                rec.wall_s = time.monotonic() - t0

                trace = result.trace
                rec.input_tokens = trace.input_tokens
                rec.output_tokens = trace.output_tokens
                rec.cached_tokens = trace.cached_tokens
                rec.tool_cost_usd = trace.tool_cost_usd
                self.spent_usd += trace.cost_usd()

                snap = await asyncio.to_thread(env.snapshot, handle)
                try:
                    rec.trace_uri = self.blobs.put_trace(job.run_id, attempt, trace)
                    rec.snapshot_uri = self.blobs.put_snapshot(job.run_id, attempt, snap)
                except Exception as exc:
                    rec.status, rec.error = "infra_error", f"persist: {exc!r}"
                    return rec

                for s in score_run(job.task, snap, trace):
                    self.store.put_score(job.run_id, s)
                return rec
            finally:
                await asyncio.to_thread(env.teardown, handle)
