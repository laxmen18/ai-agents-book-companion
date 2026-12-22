#!/usr/bin/env python3
"""Section 43.3.3: where hedging pays, and what it costs.

    python3 scripts/ch43_hedge.py [--calls 200000]

A hedge sends a duplicate of a call that has outlasted its p95 and takes
whichever copy answers first. Whether that helps depends on one thing:
how much of the call's latency belongs to the REQUEST (and so is the same
for the duplicate) and how much to that particular ATTEMPT (and so is drawn
again). This draws latencies for three kinds of call from distributions
that differ in exactly that, and reports the tail before and after.

    retrieval           a fast path and, one time in sixteen, a slow path
                        through the index; nothing depends on the request
    short model call    time to first token has the same kind of slow path;
                        the 10 to 40 output tokens are the request's
    long generation     1,000 to 6,000 output tokens, which are the request's,
                        at a per-token rate that barely varies

The loser of a hedged pair is cancelled when the winner returns and is
billed for the tokens it had produced by then.

Nothing here was measured against a provider. The distributions are the
functions below; the arithmetic is exact for them and for nothing else.
"""
import argparse
import random


def retrieval(rng):
    def attempt():
        slow = rng.random() < 1 / 16
        return rng.lognormvariate(-0.5 if slow else -2.5, 0.5 if slow else 0.35), 0.0
    return attempt


def short_model_call(rng):
    tokens = rng.uniform(10, 40)                    # the request's: the duplicate shares it

    def attempt():
        slow = rng.random() < 1 / 16
        ttft = rng.lognormvariate(0.4 if slow else -1.0, 0.5 if slow else 0.3)
        return ttft + tokens * rng.lognormvariate(-4.2, 0.1), ttft
    attempt.tokens = tokens
    return attempt


def long_generation(rng):
    tokens = rng.lognormvariate(7.6, 0.45)
    tokens = min(6_000.0, max(1_000.0, tokens))

    def attempt():
        ttft = rng.lognormvariate(-1.0, 0.3)
        return ttft + tokens * rng.lognormvariate(-4.2, 0.1), ttft
    attempt.tokens = tokens
    return attempt


def quantile(xs, q):
    return xs[int(q * (len(xs) - 1))]


def measure(kind, n, seed):
    rng = random.Random(seed)
    requests = [kind(rng) for _ in range(n)]
    first = [r() for r in requests]
    plain = sorted(lat for lat, _ in first)
    p50, p95, p99 = (quantile(plain, q) for q in (0.50, 0.95, 0.99))
    hedged, extra_calls, extra_tokens, all_tokens = [], 0, 0.0, 0.0
    for r, (lat, ttft) in zip(requests, first):
        tokens = getattr(r, "tokens", 0.0)
        all_tokens += tokens
        if lat <= p95:
            hedged.append(lat)
            continue
        extra_calls += 1
        lat2, ttft2 = r()
        done = min(lat, p95 + lat2)
        hedged.append(done)
        if tokens:                       # the loser's share of the output, when it was cancelled
            if lat <= p95 + lat2:        # the original won; the duplicate ran for (lat - p95)
                ran, t0, total = lat - p95, ttft2, lat2
            else:                        # the duplicate won; the original ran for `done`
                ran, t0, total = done, ttft, lat
            extra_tokens += tokens * min(1.0, max(0.0, (ran - t0) / (total - t0)))
    hedged.sort()
    return {"ratio": p99 / p50, "p99": p99, "hedged_p99": quantile(hedged, 0.99),
            "calls": extra_calls / n, "tokens": extra_tokens / all_tokens if all_tokens else None}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--calls", type=int, default=200_000)
    a = ap.parse_args()
    print(f"{a.calls:,} calls of each kind, hedged at their own p95\n")
    print(f"{'call':20} {'p99/p50':>8} {'p99':>9} {'p99 hedged':>11} {'change':>8} "
          f"{'extra requests':>15} {'extra tokens':>13}")
    for label, kind in (("retrieval", retrieval), ("short model call", short_model_call),
                        ("long generation", long_generation)):
        m = measure(kind, a.calls, seed=43)
        tokens = "none" if m["tokens"] is None else f"+{m['tokens']:.1%}"
        print(f"{label:20} {m['ratio']:>7.1f}x {m['p99']:>7.2f} s {m['hedged_p99']:>9.2f} s "
              f"{m['hedged_p99'] / m['p99'] - 1:>+8.0%} {'+' + format(m['calls'], '.1%'):>15} "
              f"{tokens:>13}")


if __name__ == "__main__":
    main()
