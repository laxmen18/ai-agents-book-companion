#!/usr/bin/env python3
"""Section 40.4: starvation, and the yield that fixes it.

    python3 scripts/ch40_starvation.py [--seeds 200] [--workers 8]

A discrete-event simulation in virtual time. What is simulated is the work:
a step is a duration drawn from a seeded distribution, not a model call.
What is NOT simulated is the scheduler: every claim is the real
SqliteStateStore.claim_next (so the real ORDER BY), every decision to give
a worker back is the real Scheduler.should_yield, and every yield is the
real store.yield_run.

The workload of the section: forty background runs of sixty steps and ten
interactive runs of six steps arrive uniformly over five minutes, to eight
workers. A step takes about 2.5 s (log-normal, sigma 0.5). Giving a run
back and taking the next costs 10 ms. The same seeded workloads are replayed
under every configuration, so the rows differ only in the scheduler.

Reported, over all seeds:
  wait      time from an interactive run's arrival to the start of its
            first step: median, 99th percentile
  > 60 s    share of interactive runs that waited more than a minute
  done      the same, to the end of its last step
  bg turn   mean time from a background run's arrival to its completion,
            relative to the first row: what sharing costs the runs that share
  bg last   mean time at which the last background run finished, relative
            to the first row: what yielding costs in throughput
  yields    mean number of yields per workload
"""
import argparse
import heapq
import math
import pathlib
import random
import statistics
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import durable                                              # noqa: E402
from durable import RunState                                # noqa: E402
from scheduler import Claim, SchedConfig, Scheduler         # noqa: E402
from store import SqliteStateStore                          # noqa: E402

INTERACTIVE, BACKGROUND = 10, 0


def workload(seed: int, n_bg=40, n_int=10, window=300.0, bg_steps=60, int_steps=6,
             mean_step=2.5, sigma=0.5):
    rng = random.Random(seed)
    mu = math.log(mean_step) - sigma * sigma / 2
    runs = []
    for kind, n, steps, prio in (("bg", n_bg, bg_steps, BACKGROUND),
                                 ("int", n_int, int_steps, INTERACTIVE)):
        for i in range(n):
            runs.append({"id": f"{kind}{i:02d}", "kind": kind, "priority": prio,
                         "arrives": rng.uniform(0, window),
                         "steps": [rng.lognormvariate(mu, sigma) for _ in range(steps)]})
    return sorted(runs, key=lambda r: r["arrives"])


def simulate(runs, cfg: SchedConfig, *, workers=8, yield_cost=0.010, same_priority=False):
    clock = [0.0]
    durable.CLOCK = lambda: clock[0]
    store = SqliteStateStore(install_blobs=False)
    sched = Scheduler(store, cfg)
    by_id = {r["id"]: r for r in runs}
    left = {r["id"]: list(r["steps"]) for r in runs}
    first, done, yields = {}, {}, 0
    idle = [f"w{i}" for i in range(workers)]
    heap, n = [], 0

    def push(t, kind, *payload):
        nonlocal n
        n += 1
        heapq.heappush(heap, (t, n, kind, payload))

    def dispatch(worker):
        rid = store.claim_next(worker, ttl_s=1e9)
        if rid is None:
            idle.append(worker)
            return
        first.setdefault(rid, clock[0])
        claim = Claim(rid, priority=0 if same_priority else by_id[rid]["priority"])
        push(clock[0] + left[rid][0], "step", worker, claim)

    for r in runs:
        push(r["arrives"], "arrive", r)
    while heap:
        clock[0], _, kind, payload = heapq.heappop(heap)
        if kind == "arrive":
            r, = payload
            store.create(RunState.new(r["id"], goal="", principal="sim"),
                         priority=0 if same_priority else r["priority"])
            if idle:
                dispatch(idle.pop())
        elif kind == "free":
            dispatch(payload[0])
        else:
            worker, claim = payload
            rid = claim.run_id
            left[rid].pop(0)
            claim.steps += 1
            if not left[rid]:
                store.db.execute("UPDATE runs SET status='completed', worker_id=NULL "
                                 "WHERE run_id=?", (rid,))
                done[rid] = clock[0]
                dispatch(worker)
            elif sched.should_yield(claim):
                store.yield_run(rid, worker)
                yields += 1
                push(clock[0] + yield_cost, "free", worker)
            else:
                push(clock[0] + left[rid][0], "step", worker, claim)
    waits = [first[r["id"]] - r["arrives"] for r in runs if r["kind"] == "int"]
    turnaround = [done[r["id"]] - r["arrives"] for r in runs if r["kind"] == "int"]
    bg = [r for r in runs if r["kind"] == "bg"]
    bg_turn = sum(done[r["id"]] - r["arrives"] for r in bg) / len(bg)
    bg_last = max(done[r["id"]] for r in bg)
    return waits, turnaround, bg_turn, bg_last, yields


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(math.ceil(q * len(xs))) - 1)]


CONFIGS = [
    ("no yield", SchedConfig(None, preempt=False)),
    ("fairness, 50", SchedConfig(50, preempt=False)),
    ("fairness, 10", SchedConfig(10, preempt=False)),
    ("fairness, 5", SchedConfig(5, preempt=False)),
    ("fairness, 1", SchedConfig(1, preempt=False)),
    ("preemption only", SchedConfig(None, preempt=True)),
    ("preemption + 10", SchedConfig(10, preempt=True)),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=200)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--yield-cost", type=float, default=0.010)
    a = ap.parse_args()

    print(f"{a.seeds} seeded workloads x {len(CONFIGS)} configurations; "
          f"{a.workers} workers; yield cost {a.yield_cost * 1000:.0f} ms; "
          f"python {sys.version.split()[0]}\n")
    print(f"{'configuration':<18}{'wait p50':>10}{'wait p99':>10}{'> 60 s':>9}"
          f"{'done p50':>10}{'done p99':>10}{'bg turn':>9}{'bg last':>9}{'yields':>8}")
    base = None
    for name, cfg in CONFIGS:
        waits, turn, bgt, bgl, ys = [], [], [], [], []
        for seed in range(a.seeds):
            w, t, bt, bl, y = simulate(workload(seed), cfg, workers=a.workers,
                                       yield_cost=a.yield_cost)
            waits += w
            turn += t
            bgt.append(bt)
            bgl.append(bl)
            ys.append(y)
        base = base or (statistics.mean(bgt), statistics.mean(bgl))
        late = sum(1 for w in waits if w > 60) / len(waits)
        print(f"{name:<18}{pct(waits, .5):>9.1f}s{pct(waits, .99):>9.1f}s{late:>8.1%}"
              f"{pct(turn, .5):>9.1f}s{pct(turn, .99):>9.1f}s"
              f"{statistics.mean(bgt) / base[0]:>9.2f}{statistics.mean(bgl) / base[1]:>9.3f}"
              f"{statistics.mean(ys):>8.0f}")
    total = sum(sum(r["steps"]) for r in workload(0))
    print(f"\nwork in one workload: about {total:,.0f} worker-seconds "
          f"({total / a.workers:,.0f} s of {a.workers} workers)")
    durable.CLOCK = lambda: __import__("time").time()


if __name__ == "__main__":
    main()
