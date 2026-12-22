#!/usr/bin/env python3
"""Section 42.2.1: how long should a lease be?

    python3 scripts/ch42_lease.py [--seeds 40]

A discrete-event simulation in virtual time. The work is simulated; the
lease is not: every claim is SqliteStateStore.claim_next, every renewal is
store.renew, a lease expires when the store's clock passes it, and a
worker that has lost its run finds out the way a real one does, from the
fenced commit matching no row.

Workload: 200 runs of 20 steps, 8 workers. A step takes about 2.5 s
(log-normal, sigma 0.5); one step in twenty is a long call (a test suite,
a deep reasoning turn) of about 30 s (sigma 0.8). One worker is killed at
a random moment.

Two ways of keeping a lease alive:
  between steps   the worker renews when a step ends, as section 38.5's
                  loop does. A step longer than the lease loses the run.
  heartbeat       a timer renews every third of the lease while the step
                  runs. Only a stall of the whole process can lose the
                  run: here one step in 500 freezes for an exponentially
                  distributed time with a mean of 10 s (a GC pause, a
                  frozen container, a database that stopped answering).
                  That stall model is an assumption, stated; change it
                  with --stall-every and --stall-mean.

Reported per lease length, over all seeds:
  spurious   reclaims of a run whose worker was alive, per 100 claims
  redone     steps executed twice because of them, per 1,000 steps
  stall      after the crash: seconds until the dead worker's run was
             claimed again (mean, worst)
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
from durable import Lease, LeaseLost, RunState              # noqa: E402
from store import SqliteStateStore                          # noqa: E402


def step_time(rng) -> float:
    if rng.random() < 0.05:
        return rng.lognormvariate(math.log(30.0) - 0.32, 0.8)
    return rng.lognormvariate(math.log(2.5) - 0.125, 0.5)


def simulate(seed: int, ttl: float, heartbeat: bool, *, runs=200, steps=20, workers=8,
             stall_every=500, stall_mean=10.0, poll=1.0):
    rng = random.Random(seed)
    clock = [0.0]
    durable.CLOCK = lambda: clock[0]
    store = SqliteStateStore(install_blobs=False)
    for i in range(runs):
        store.create(RunState.new(f"r{i:03d}", goal="", principal="sim"))
    left = {f"r{i:03d}": steps for i in range(runs)}
    crash_at = rng.uniform(60, 300)
    dead = "w0"
    heap, n = [], 0
    stats = {"claims": 0, "spurious": 0, "redone": 0, "steps": 0, "stall": None}
    holder_alive = {}                   # run -> worker believed to hold it
    crashed_run = [None, None]          # (run, time of crash)

    def push(t, kind, *payload):
        nonlocal n
        n += 1
        heapq.heappush(heap, (t, n, kind, payload))

    def try_claim(worker):
        if worker == dead and clock[0] >= crash_at:
            return
        rid = store.claim_next(worker, ttl_s=ttl)
        if rid is None:
            if any(left.values()):
                push(clock[0] + poll, "poll", worker)
            return
        stats["claims"] += 1
        prev = holder_alive.get(rid)
        if prev is not None and prev != worker:
            if crashed_run[0] == rid and stats["stall"] is None and prev == dead:
                stats["stall"] = clock[0] - crashed_run[1]
            else:
                stats["spurious"] += 1
        holder_alive[rid] = worker
        start_step(worker, rid, store.row(rid)["seq"])

    def start_step(worker, rid, seq):
        d = step_time(rng)
        stall = (0.0, 0.0)
        if rng.randrange(stall_every) == 0:
            stall = (rng.uniform(0, d), rng.expovariate(1.0 / stall_mean))
        end = clock[0] + d + stall[1]
        if heartbeat:
            t = clock[0] + ttl / 3
            s0 = clock[0] + stall[0]
            while t < end:
                if not (s0 <= t < s0 + stall[1]):       # a frozen process sends nothing
                    push(t, "beat", worker, rid)
                t += ttl / 3
        push(end, "done", worker, rid, seq)

    for w in range(workers):
        push(0.0, "poll", f"w{w}")
    while heap:
        clock[0], _, kind, payload = heapq.heappop(heap)
        worker = payload[0]
        if worker == dead and clock[0] >= crash_at:
            if crashed_run[0] is None:
                held = store.db.execute("SELECT run_id FROM runs WHERE worker_id=? "
                                        "AND status='running'", (dead,)).fetchone()
                crashed_run[:] = [held[0] if held else "", crash_at]
            continue                                    # a dead worker does nothing
        if kind == "poll":
            try_claim(worker)
        elif kind == "beat":
            _, rid = payload
            try:
                store.renew(Lease(rid, worker, 0.0), ttl_s=ttl)
            except LeaseLost:
                pass                                    # it will find out at the commit
        else:
            _, rid, seq = payload
            stats["steps"] += 1
            # The fenced commit: the statement shape of section 39.7.
            ok = store.db.execute(
                "UPDATE runs SET seq=seq+1 WHERE run_id=? AND seq=? AND worker_id=? "
                "AND status='running'", (rid, seq, worker)).rowcount == 1
            if not ok:
                stats["redone"] += 1                    # somebody else has it: work wasted
                try_claim(worker)
                continue
            left[rid] -= 1
            if left[rid] == 0:
                store.db.execute("UPDATE runs SET status='completed', worker_id=NULL "
                                 "WHERE run_id=?", (rid,))
                holder_alive.pop(rid, None)
                try_claim(worker)
                continue
            try:
                store.renew(Lease(rid, worker, 0.0), ttl_s=ttl)
            except LeaseLost:                           # expired while we worked
                try_claim(worker)
                continue
            start_step(worker, rid, seq + 1)
    return stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=40)
    ap.add_argument("--stall-every", type=int, default=500)
    ap.add_argument("--stall-mean", type=float, default=10.0)
    a = ap.parse_args()
    print(f"{a.seeds} seeded workloads; 200 runs x 20 steps, 8 workers; "
          f"one step in {a.stall_every} stalls for a mean of {a.stall_mean:.0f} s; "
          f"python {sys.version.split()[0]}\n")
    print(f"{'lease':>7} | {'between steps':^27} | {'heartbeat':^27} | {'stall after crash':^19}")
    print(f"{'':>7} | {'spurious/100':>13}{'redone/1000':>14} | "
          f"{'spurious/100':>13}{'redone/1000':>14} | {'mean':>8}{'worst':>10}")
    for ttl in (10.0, 30.0, 60.0, 300.0):
        cells, stalls = [], []
        for hb in (False, True):
            tot = {"claims": 0, "spurious": 0, "redone": 0, "steps": 0}
            for seed in range(a.seeds):
                s = simulate(seed, ttl, hb, stall_every=a.stall_every, stall_mean=a.stall_mean)
                for k in tot:
                    tot[k] += s[k]
                if hb and s["stall"] is not None:
                    stalls.append(s["stall"])
            cells.append((100 * tot["spurious"] / tot["claims"],
                          1000 * tot["redone"] / tot["steps"]))
        print(f"{ttl:>6.0f}s | {cells[0][0]:>13.1f}{cells[0][1]:>14.1f} | "
              f"{cells[1][0]:>13.2f}{cells[1][1]:>14.2f} | "
              f"{statistics.mean(stalls):>7.0f}s{max(stalls):>9.0f}s")
    durable.CLOCK = lambda: __import__("time").time()


if __name__ == "__main__":
    main()
