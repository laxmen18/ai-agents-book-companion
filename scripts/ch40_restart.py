#!/usr/bin/env python3
"""Section 40.6.1: what a restart re-executes.

    python3 scripts/ch40_restart.py

Runs the fourteen-node triage graph (fixtures/triage.py) once, then
restarts it four ways and counts what the tools were really asked to do.
The counts are exact and reproduce anywhere. The dollar column is the
plan's own estimates summed over the nodes that executed (0.03 for a node
backed by a model, 0.002 for one that is not); it shows the proportion, not
a price.
"""
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

from durable import RunStatus, SimplePolicy                     # noqa: E402
from graph import GraphConfig, WorkerPool, restart              # noqa: E402
from graphrun import GraphRunDeps, graph_work                   # noqa: E402
from store import SqliteStateStore                              # noqa: E402
import triage                                                   # noqa: E402

store, runs = SqliteStateStore(), [0]


def run(g, *, reuse=True, repeat_effects=True, versions=None):
    runs[0] += 1
    desk = triage.Desk()
    desk.versions.update(versions or {})
    p = triage.plane(desk)
    deps = GraphRunDeps(store=store, tools=p, policy=SimplePolicy(p), pool=WorkerPool(4),
                        cfg=GraphConfig(repeat_effects=repeat_effects), reuse=reuse)
    rid = deps.gstore.create(f"triage-{runs[0]}", g, principal="support")
    state = graph_work(deps, "w", rid)
    deps.pool.close()
    cost = sum(g.nodes[n].est_cost_usd * k for n, k in
               ((("post" if t == "post_note" else t), k) for t, k in desk.executed.items()))
    model_nodes = sum(k for t, k in desk.executed.items()
                      if triage.TOOLS.get(t, {}).get("model"))
    return state, desk, cost, model_nodes


def row(label, state, desk, cost, model_nodes):
    n = sum(desk.executed.values())
    status = state.status.value if state.status is not RunStatus.COMPLETED else ""
    print(f"{label:<44}{n:>6}{model_nodes:>8}{cost:>9.3f}{desk.executed['post_note']:>8}  "
          f"{status}")


def main() -> None:
    g = triage.triage_graph()
    print(f"{'':<44}{'nodes':>6}{'model':>8}{'est. $':>9}{'effects':>8}")
    row("first run", *run(g))
    edited = {"summarise": {"prompt": "Summarise for the customer."}}
    row("restart, prompt edited: no reuse", *run(restart(g, edited), reuse=False))
    row("restart, prompt edited: content-keyed reuse", *run(restart(g, edited)))
    row("restart, query respelled, same results",
        *run(restart(g, {"search_kb": {"query": " Billing Address NULL"}}),
             repeat_effects=False))
    row("restart, query changed",
        *run(restart(g, {"search_kb": {"query": "shipping address"}})))
    row("restart, nothing changed", *run(restart(g, {}), repeat_effects=False))
    row("restart, new version of one tool", *run(restart(g, {}), versions={"rerank": "2"},
                                                 repeat_effects=False))


if __name__ == "__main__":
    main()
