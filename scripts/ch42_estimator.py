#!/usr/bin/env python3
"""Section 42.5.1: what the output estimate costs.

    python3 scripts/ch42_estimator.py [--calls 4000] [--seeds 20]

A token bucket reserves an estimate of a reply before the reply exists.
Whatever the estimate exceeds the truth by is capacity nobody else can use
until the call ends; whatever it falls short by is charged to the bucket
afterwards. This prints both, for the request's own output cap and for the
rolling quantile in `queues.OutputEstimator`.

The output lengths are drawn from a log-normal distribution (median about
1,100 tokens, 80th percentile about 2,500). That shape is an assumption,
and it is the two parameters at the top of this file; nothing was measured
against a provider.
"""
import argparse
import pathlib
import random
import statistics
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

from queues import OutputEstimator                          # noqa: E402

MU, SIGMA = 7.0, 1.0            # exp(7) is 1,097 tokens
CAP = 8_000                     # the output cap the request carries


def one(seed: int, calls: int, quantile: float | None):
    rng = random.Random(seed)
    est = OutputEstimator(quantile=quantile or 0.8)
    held = short = low = 0
    for _ in range(calls):
        n = min(CAP, int(rng.lognormvariate(MU, SIGMA)))
        guess = CAP if quantile is None else est.estimate("m", True, CAP)
        held += max(0, guess - n)
        short += max(0, n - guess)
        low += n > guess
        est.observe("m", True, n)
    return held / calls, short / calls, 100 * low / calls


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", type=int, default=4_000)
    ap.add_argument("--seeds", type=int, default=20)
    a = ap.parse_args()
    rows = [("the request's cap", None), ("rolling p50", 0.5), ("rolling p80", 0.8),
            ("rolling p95", 0.95)]
    print(f"{a.calls} calls x {a.seeds} seeds; output cap {CAP:,}; "
          f"log-normal mu={MU} sigma={SIGMA}\n")
    print(f"{'estimate':20} {'held idle/call':>15} {'charged later/call':>19} {'guessed low':>12}")
    base = None
    for label, q in rows:
        runs = [one(s, a.calls, q) for s in range(a.seeds)]
        held, short, low = (statistics.mean(r[i] for r in runs) for i in range(3))
        base = base or held
        print(f"{label:20} {held:>11,.0f} tok {short:>15,.0f} tok {low:>10.1f} %"
              f"   ({held / base:.0%} of the cap's)")


if __name__ == "__main__":
    main()
