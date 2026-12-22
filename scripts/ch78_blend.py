#!/usr/bin/env python3
"""Section 78.3: three ways to handle support tickets, blended over all traffic.

    python3 scripts/ch78_blend.py

Arithmetic on section 78.3.2's per-group figures, which are illustrative.
What this script fixes is the step from those figures to the blended table
and to section 78.3.4's sensitivity table, so that the step is not done by
hand.
"""
MIX = {"structured": 0.60, "judgement": 0.25, "human-only": 0.15}

# resolved, cost of the automation per ticket, harmful outcomes: section 78.3.2
TREE = {"structured": (0.95, 0.003, 0.001), "judgement": (0.40, 0.003, 0.002)}
AGENT = {"structured": (0.90, 0.06, 0.004), "judgement": (0.78, 0.14, 0.005),
         "human-only": (0.35, 0.14, 0.06)}


def blended(design: str, escalation: float = 5.0, agent_price: float = 1.0) -> dict:
    """Per ticket, across all traffic. A human who picks up a ticket costs
    `escalation`; a human-only ticket costs a dollar more than that handled
    directly, and three dollars more after an agent has failed on it."""
    direct, after_failure = escalation + 1.0, escalation + 3.0
    resolved = cost = harm = 0.0
    for group, share in MIX.items():
        if design == "agent":
            path = AGENT
        elif design == "tree":
            path = TREE
        else:                                   # routed, with a router that is always right
            path = {"structured": TREE, "judgement": AGENT}.get(group, {})
        if group not in path:                   # goes straight to a person
            cost += share * direct
            continue
        ok, automation, harmful = path[group]
        if path is AGENT:
            automation *= agent_price
        resolved += share * ok
        harm += share * harmful
        cost += share * automation
        cost += share * (1 - ok) * (after_failure if group == "human-only" else escalation)
    return {"resolved": resolved, "cost": cost, "harm": harm}


def comparison() -> list[tuple]:
    return [(d, blended(d)) for d in ("agent", "tree", "routed")]


def sensitivity() -> list[tuple]:
    return [(e, blended("agent", e)["cost"], blended("tree", e)["cost"],
             blended("routed", e)["cost"], blended("routed", e, agent_price=0.5)["cost"])
            for e in (2.0, 5.0, 10.0)]


def main() -> None:
    for design, b in comparison():
        print(f"{design:<7} resolved {100 * b['resolved']:.1f}%   cost ${b['cost']:.4f}   "
              f"harm {100 * b['harm']:.2f}%")
    print("\nescalation   agent    tree   routed   routed, agent at half price")
    for e, agent, tree, routed, half in sensitivity():
        print(f"${e:<9.0f} {agent:>7.2f} {tree:>7.2f} {routed:>8.2f} {half:>8.2f}")


if __name__ == "__main__":
    main()
