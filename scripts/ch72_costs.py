#!/usr/bin/env python3
"""Section 72.2: what a run's input costs, as its length grows.

    python3 scripts/ch72_costs.py

Arithmetic, not measurement: the formulas of section 72.2 evaluated at the
book's illustrative prices, so that the tables in the chapter are a program's
output and not somebody's spreadsheet.
"""
P_IN, P_OUT = 3.00e-6, 15.00e-6        # dollars per token: section 10.4.2's illustrative prices
R = 0.1                                # a cache read costs this fraction of the input price
PREFIX, GROWTH = 9_300, 2_100          # section 72.1's run: stable prefix, tokens added per step
CAP, SUMMARY = 40_000, 12_000          # compact when the history passes CAP, down to SUMMARY


def sent(n: int) -> int:
    """T(n): every input token sent in n steps."""
    return n * PREFIX + GROWTH * n * (n - 1) // 2


def uncached(n: int) -> float:
    return P_IN * sent(n)


def cached(n: int) -> float:
    """A warm, stable prefix: only what is new at each step is paid in full."""
    full_price = PREFIX + GROWTH * (n - 1)
    return P_IN * (R * sent(n) + (1 - R) * full_price)


def compacted(n: int, summariser: str) -> tuple[float, int]:
    """Cached, with the history cut back to SUMMARY whenever it has passed CAP.

    The summary has to be written by a model call, and what that call's input
    costs depends on who makes it:
      "shared"   the run's own model, same prefix: it reads prefix and history
                 from the cache
      "separate" another prompt or another model: it reads the history at the
                 full input price and has no prefix to read
    Either way the summary is new text to the next step, paid for in full.
    The summary's OUTPUT tokens are not counted here: this is input cost.
    """
    history = in_cache = compactions = 0
    cost = 0.0
    for step in range(1, n + 1):
        if history > CAP:
            compactions += 1
            cost += (P_IN * R * (PREFIX + history) if summariser == "shared"
                     else P_IN * history)
            history, in_cache = SUMMARY, 0
        cost += P_IN * PREFIX * (1 if step == 1 else R)
        cost += P_IN * (R * in_cache + (history - in_cache))
        in_cache = history
        history += GROWTH
    return cost, compactions


def growth_table() -> list[tuple]:
    rows = []
    for n in (10, 20, 40, 80, 160):
        shared, count = compacted(n, "shared")
        separate, _ = compacted(n, "separate")
        rows.append((n, uncached(n), cached(n), shared, separate, count))
    return rows


def reasoning_table() -> list[tuple]:
    """Section 72.2.1: fewer steps, with reasoning tokens billed as output."""
    return [(n, cached(n), *(cached(n) + n * per_step * P_OUT for per_step in (1_000, 3_000, 8_000)))
            for n in (30, 20, 12)]


def miss_at(step: int) -> float:
    """What one cache miss costs at a given step: its whole context at full price."""
    return (1 - R) * P_IN * (PREFIX + GROWTH * step)


def broken_prefix(every: int, n: int = 40) -> float:
    """Section 30.7.3: the cached run, with the prefix changed at every
    `every`-th step before the last, so that step pays full price for all of
    its context."""
    misses = [k for k in range(every, n, every)] if every > 1 else list(range(1, n + 1))
    if every == 1:
        return uncached(n)
    return cached(n) + sum((1 - R) * P_IN * (PREFIX + GROWTH * (k - 1)) for k in misses)


def chapter_10(n: int) -> dict:
    """Section 10.4.2: a smaller run (6,000-token prefix, 800 tokens a step,
    150 output tokens a step), priced three ways. Compaction there is the
    chapter's simpler model: input per step stops growing at 18,000 tokens,
    and the cost of writing the summaries is left out, as the chapter says."""
    prefix, growth, out, flat_at = 6_000, 800, 150, 18_000
    tokens = sum(prefix + growth * i for i in range(n))
    capped = sum(min(prefix + growth * i, flat_at) for i in range(n))
    output = n * out * P_OUT
    new = n * growth
    return {"naive": (tokens, P_IN * tokens + output),
            "cached": (tokens, P_IN * (R * (tokens - new) + new) + output),
            "compacted": (capped, P_IN * (R * (capped - new) + new) + output)}


def main() -> None:
    print(f"{'steps':>5} {'no cache':>9} {'cached':>8} {'+compaction,':>14} {'+compaction,':>14} {'compactions':>12}")
    print(f"{'':>5} {'':>9} {'':>8} {'shared cache':>14} {'separate call':>14}")
    for n, none, warm, shared, separate, count in growth_table():
        print(f"{n:>5} {none:>9.2f} {warm:>8.2f} {shared:>14.2f} {separate:>14.2f} {count:>12}")
    base = {n: warm for n, _, warm, *_ in growth_table()}
    print("\nsaved by compaction, against the cached run")
    for n, _, warm, shared, separate, _ in growth_table()[2:]:
        print(f"{n:>5}   shared {100 * (1 - shared / warm):>4.0f}%   separate {100 * (1 - separate / warm):>4.0f}%")
    print("\nsteps  input  +1,000/step  +3,000/step  +8,000/step")
    for n, base_cost, a, b, c in reasoning_table():
        print(f"{n:>5} {base_cost:>6.2f} {a:>12.2f} {b:>12.2f} {c:>12.2f}")
    print(f"\none cache miss at step 40: ${miss_at(40):.2f}")
    print(f"re-reads overtake new tokens after step {2 * (1 - R) / R:.0f}")
    print("\nsection 30.7.3: prefix broken every k steps, 40-step run")
    for k in (0, 5, 1):
        cost = cached(40) if k == 0 else broken_prefix(k)
        print(f"  {'never' if k == 0 else k:>5}  ${cost:.2f}  {cost / cached(40):.1f}x")
    print("\nsection 10.4.2")
    for n in (30, 100):
        for name, (tokens, cost) in chapter_10(n).items():
            print(f"  {n:>3} steps  {name:<10} {tokens:>9,} tokens  ${cost:.2f}")


if __name__ == "__main__":
    main()
