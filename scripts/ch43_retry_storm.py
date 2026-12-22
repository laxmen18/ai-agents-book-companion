#!/usr/bin/env python3
"""Section 43.3.4: what layers of retries do to an outage, and what waiting does.

    python3 scripts/ch43_retry_storm.py [--seeds 20]

A simulation in virtual time. Runs arrive at a steady rate; each takes ten
steps; each step is one request to a provider that can serve a fixed number
of requests per second and refuses the rest at once. For ninety seconds the
provider's capacity drops to a quarter. What changes between rows is what
happens to a refused request:

    4 layers            client x3, adapter x3, step x3, run x2: up to 54 sends
    2 layers            adapter x3, step x3: up to 9
    1 layer             step x3
    1 layer + budget    step x3, each retry asking the real RetryBudget
    none                a refused request fails its run
    wait                nothing retries. The run backs off and comes back:
                        the real ReliableGateway (breaker, retry budget,
                        spread return) behind Chapter 42's real TokenBucket

In the first five rows every layer backs off with full jitter (24.2.2),
and a step whose attempts are exhausted fails its run, which is what a
retry policy with nothing behind it does.

What is real: reliability.RetryBudget, Breaker and ReliableGateway, and
queues.TokenBucket, all on the simulation's clock. What is assumed: the
arrival rate, the capacity, the depth and length of the degradation, and a
server that refuses at once when it is over capacity. They are the
constants below. Change them and the magnitudes move.
"""
import argparse
import heapq
import pathlib
import random
import statistics
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

from durable import RateLimited                             # noqa: E402
from queues import TokenBucket                              # noqa: E402
from reliability import HealthView, Reliability, ReliableGateway, RetryBudget   # noqa: E402
from tools import Transient                                 # noqa: E402

ARRIVALS_PER_S = 5.0            # runs
STEPS = 10                      # requests per run, one after another
THINK_S = 1.0                   # mean time between a run's steps
CAPACITY = 80.0                 # requests per second the provider can serve
DEGRADED = 0.25                 # fraction of capacity left during the incident
START, END, HORIZON = 120.0, 210.0, 900.0
BASE_S, CAP_S = 0.25, 8.0
NORMAL = ARRIVALS_PER_S * STEPS         # requests per second on a good day

CONFIGS = [
    ("4 (client, adapter, step, run)", [2, 3, 3, 3], False),
    ("2 (adapter, step)", [3, 3], False),
    ("1 (step)", [3], False),
    ("1 (step) + budget", [3], True),
    ("0", [1], False),
    ("0, and the run waits", None, False),
]


class Provider:
    """Serves `capacity` requests a second, with one second of burst, and
    refuses the rest at once."""

    def __init__(self):
        self.tokens, self.at = CAPACITY, 0.0
        self.sent = [0] * int(HORIZON + 2)
        self.refused = [0] * int(HORIZON + 2)

    def capacity(self, t: float) -> float:
        return CAPACITY * (DEGRADED if START <= t < END else 1.0)

    def ask(self, t: float) -> bool:
        cap = self.capacity(t)
        self.tokens = min(cap, self.tokens + (t - self.at) * cap)
        self.at = t
        self.sent[int(t)] += 1
        if self.tokens >= 1.0:
            self.tokens -= 1.0
            return True
        self.refused[int(t)] += 1
        return False


def wait_before(k: int, layers: list[int], rng: random.Random) -> float:
    """The backoff before send number k (0-based) of a nest of retry
    loops, outermost first. The loop that has just come round is the
    deepest one whose counter is not zero; it sleeps, and the loops inside
    it start again."""
    digits = []
    for size in reversed(layers):
        digits.append(k % size)
        k //= size
    for d in digits:                    # innermost first
        if d:
            return rng.uniform(0, min(CAP_S, BASE_S * 2 ** (d - 1)))
    return 0.0


def simulate(layers: list[int] | None, budgeted: bool, seed: int, incident: bool = True) -> dict:
    rng = random.Random(seed)
    now = [0.0]
    clock = lambda: now[0]
    provider = Provider()
    if not incident:
        provider.capacity = lambda t: CAPACITY
    budget = RetryBudget(clock=clock) if budgeted else None
    waiting = layers is None
    if waiting:
        class Inner:
            def complete(self, req, cap):
                if not provider.ask(now[0]):
                    raise Transient("503")
                return "ok"
        rel = Reliability(health=HealthView(clock=clock), retries=RetryBudget(clock=clock),
                          rng=rng, clock=clock)
        gateway = ReliableGateway(Inner(), rel)
        limiter = TokenBucket(int(CAPACITY), CAPACITY, clock)       # 42.5, in requests
    most = 1
    for size in layers or [1]:
        most *= size
    heap: list = []                     # (when, tiebreak, run, step, send number)
    arrived, finished = {}, {}
    t, n = 0.0, 0
    while t < HORIZON - 200:
        t += rng.expovariate(ARRIVALS_PER_S)
        heapq.heappush(heap, (t, rng.random(), n, 0, 0))
        arrived[n] = t
        n += 1
    failed = set()
    served_for: dict[int, int] = {}
    while heap:
        when, _, run, step, k = heapq.heappop(heap)
        if when >= HORIZON:
            break
        now[0] = when
        again = None                    # when to send this step again, if it must be
        if waiting:
            call = f"{run}:{step}:{k}"
            if not limiter.reserve(call, 1):
                again = when + limiter.wait_s(1) + rng.uniform(0, 0.5)
                ok = False
            else:
                before = provider.sent[int(when)]
                try:
                    gateway.complete(None, None)
                    ok = True
                except RateLimited as wait:
                    ok, again = False, when + wait.retry_after
                limiter.settle(call, provider.sent[int(when)] - before)   # 0: nothing was sent
        else:
            ok = provider.ask(when)
            if ok and budget:
                budget.succeeded()
            if not ok and k + 1 < most and (budget is None or budget.allow()):
                again = when + wait_before(k + 1, layers, rng)
        if ok:
            served_for[run] = served_for.get(run, 0) + 1
            if step + 1 == STEPS:
                finished[run] = when
            else:
                heapq.heappush(heap, (when + rng.expovariate(1 / THINK_S), rng.random(),
                                      run, step + 1, 0))
        elif again is not None:
            heapq.heappush(heap, (again, rng.random(), run, step, k + 1))
        else:
            failed.add(run)

    affected = [r for r, at in arrived.items() if START - STEPS * THINK_S <= at < END]
    quiet = [r for r, at in arrived.items() if at < START - 3 * STEPS * THINK_S]
    usual = statistics.median(finished[r] - arrived[r] for r in quiet if r in finished)
    back = HORIZON
    for s in range(int(END), len(provider.sent) - 11):
        if not any(provider.refused[s:s + 10]):
            back = float(s)
            break
    incident = range(int(START), max(int(back), int(END)))
    took = [finished[r] - arrived[r] for r in affected if r in finished]
    return {
        "peak": max(provider.sent[int(START):int(HORIZON) - 200]) / NORMAL,
        "load": sum(provider.sent[s] for s in incident) / (NORMAL * len(incident)),
        "recovery": back - END,
        "completed": len(took) / len(affected),
        "delay": (statistics.median(took) - usual) if took else float("nan"),
        "wasted": sum(served_for.get(r, 0) for r in affected if r in failed)
                  / max(1, sum(served_for.get(r, 0) for r in affected)),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=20)
    a = ap.parse_args()
    print(f"{NORMAL:.0f} requests/s against a capacity of {CAPACITY:.0f}; "
          f"{DEGRADED:.0%} of capacity for {END - START:.0f} s; {a.seeds} seeds\n")
    print(f"{'retry layers':32} {'peak load':>10} {'load in incident':>17} "
          f"{'refusals stop':>14} {'runs completed':>15} {'their delay':>12} {'their work wasted':>18}")
    quiet = statistics.mean(simulate([1], False, s, incident=False)["peak"]
                            for s in range(a.seeds))
    print(f"{'(the same day with no incident)':32} {quiet:>9.1f}x")
    for label, layers, budgeted in CONFIGS:
        rows = [simulate(layers, budgeted, s) for s in range(a.seeds)]
        m = {k: statistics.mean(r[k] for r in rows) for k in rows[0]}
        print(f"{label:32} {m['peak']:>9.1f}x {m['load']:>16.2f}x {m['recovery']:>12.0f} s "
              f"{m['completed']:>14.0%} {m['delay']:>10.0f} s {m['wasted']:>17.0%}")


if __name__ == "__main__":
    main()
