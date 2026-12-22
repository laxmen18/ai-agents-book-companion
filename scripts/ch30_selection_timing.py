#!/usr/bin/env python3
"""Section 30.4.2: lazy greedy against naive greedy on a fixed pool.

    python3 scripts/ch30_selection_timing.py [--pool 340] [--budget 24000] [--repeat 5]

The pool is chunks of the fixture repository (20-line windows, overlapping by
10, repeated with small edits until it reaches --pool candidates, so that
redundancy is real). The scorer is a base relevance times a redundancy
penalty against everything already selected (word-set Jaccard), which is the
shape of 30.4.1's utility with the similarity term made cheap. Naive greedy
rescores every remaining candidate after every pick; lazy greedy is
select_greedy as printed.

Reports median wall time over --repeat runs, the number of scorer calls, and
whether the two selections are identical.
"""
import argparse
import pathlib
import random
import statistics
import sys
import time

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import context                                                 # noqa: E402
from context import Candidate, select_greedy                   # noqa: E402
from codebase_tools import ORDERS_SERVICE                      # noqa: E402


def build_pool(n: int, seed: int = 7) -> list[Candidate]:
    rng = random.Random(seed)
    base = []
    for p in sorted(ORDERS_SERVICE.rglob("*.py")):
        lines = p.read_text().splitlines()
        for start in range(0, max(1, len(lines)), 10):
            chunk = "\n".join(lines[start:start + 20])
            if chunk.strip():
                base.append((str(p.relative_to(ORDERS_SERVICE)), start, chunk))
    pool, i = [], 0
    while len(pool) < n:
        path, start, chunk = base[i % len(base)]
        if i >= len(base):                       # near-duplicate: small edit
            words = chunk.split()
            k = rng.randrange(len(words))
            words[k] = words[k] + "_v2"
            chunk = " ".join(words)
        pool.append(Candidate(id=f"{path}:{start}:{i}", segment="retrieved", text=chunk))
        i += 1
    return pool


def make_scorer(pool, seed: int = 11):
    rng = random.Random(seed)
    relevance = {c.id: rng.uniform(0.2, 1.0) for c in pool}
    words = {c.id: set(c.text.split()) for c in pool}
    calls = [0]

    def score(c, selected):
        calls[0] += 1
        u = relevance[c.id]
        w = words[c.id]
        for s in selected:
            o = words[s.id]
            u *= 1.0 - len(w & o) / max(1, len(w | o))
        return u
    return score, calls


def naive_greedy(pool, budget, score):
    selected, used, remaining = [], 0, list(pool)
    while remaining and used < budget:
        best, best_d = None, -1.0
        for c in remaining:
            d = score(c, selected) / c.tokens
            if d > best_d and c.tokens <= budget - used:
                best, best_d = c, d
        if best is None or best_d < context.MIN_DENSITY:
            break
        selected.append(best)
        used += best.tokens
        remaining.remove(best)
    return selected


def timed(fn, *args):
    t0 = time.perf_counter()
    out = fn(*args)
    return out, time.perf_counter() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pool", type=int, default=340)
    ap.add_argument("--budget", type=int, default=24_000)
    ap.add_argument("--repeat", type=int, default=5)
    a = ap.parse_args()
    pool = build_pool(a.pool)
    rows = {}
    for name, fn in (("naive", naive_greedy), ("lazy", select_greedy)):
        times, calls_seen, sel = [], 0, None
        for _ in range(a.repeat):
            score, calls = make_scorer(pool)
            sel, dt = timed(fn, pool, a.budget, lambda c, selected: score(c, selected))
            times.append(dt)
            calls_seen = calls[0]
        rows[name] = (statistics.median(times), calls_seen, [c.id for c in sel])
    print(f"pool {len(pool)} candidates, {sum(c.tokens for c in pool):,} tokens; "
          f"budget {a.budget:,}; median of {a.repeat}")
    for name, (t, calls, ids) in rows.items():
        print(f"  {name:<6} {t * 1000:9.1f} ms   {calls:>7,} scorer calls   {len(ids)} selected")
    same = rows["naive"][2] == rows["lazy"][2]
    print(f"  identical selection: {same}")
    print(f"  python {sys.version.split()[0]}")


if __name__ == "__main__":
    main()
