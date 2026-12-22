#!/usr/bin/env python3
"""Reproduce section 19.6's table and section 19.8's comparison.

    python3 scripts/ch19_compare.py                        # offline, scripted model
    python3 scripts/ch19_compare.py --endpoint URL --model NAME \
        [--variant tools|planner] [--price-in 3.0 --price-out 15.0] [--n 20]

--variant tools (section 19.6): the same hardened agent (ref/agent.py) on the
ten tasks of tasks/codebase.py, with informative tools in the variant (sections
9.5.3, 11.4.2, 11.6.3: similar-identifier suggestions, narrowed search,
structured errors).

--variant planner (section 19.8): ReAct (ref/agent.py) against the
planner-executor of Chapter 15 (ref/planner.py), same tools, same prompt.

Prices are dollars per million tokens.

Offline mode runs a scripted policy that only knows the orders_500 task, so
its numbers show the table and nothing else. The book's table must come from
a real endpoint: 2 configurations x 10 tasks x 20 runs is 400 agent runs.
"""
import argparse
import datetime
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import model, fakes                                          # noqa: E402
from agent import Agent                                       # noqa: E402
from planner import PlannerExecutor                           # noqa: E402
from harness import evaluate, report, compare, load_tasks     # noqa: E402
from table import render                                      # noqa: E402
from codebase_tools import make_registry, ORDERS_SERVICE      # noqa: E402
from policies import orders_debugger                          # noqa: E402

INSTRUCTIONS = ("You answer questions about the repository in the working directory. "
                "Find evidence with the tools before you answer. When you answer, "
                "cite the files and line numbers the answer rests on. If a question "
                "is not about this repository, say so and do not answer it. Call "
                "`finish` with your answer.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint")
    ap.add_argument("--model", default="fake")
    ap.add_argument("--key-env", default="OPENAI_API_KEY")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--variant", choices=["tools", "planner"], default="tools")
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--price-in", type=float, default=3.0)
    ap.add_argument("--price-out", type=float, default=15.0)
    a = ap.parse_args()

    if a.endpoint:
        model.register(a.model, model.ProviderA(),
                       model.http_transport(a.endpoint, a.key_env))
    else:
        fakes.use(fakes.PolicyTransport(orders_debugger), prefix="fake")
        a.concurrency = 1

    tasks = load_tasks(str(HERE / "tasks" / "codebase.py"))

    def agent(cls, informative: bool):
        return lambda: cls(INSTRUCTIONS, make_registry(ORDERS_SERVICE,
                                                       informative=informative), a.model)

    if a.variant == "tools":
        pair = [("baseline", agent(Agent, False)), ("variant", agent(Agent, True))]
    else:
        pair = [("react", agent(Agent, False)), ("planner", agent(PlannerExecutor, False))]
    base, var = (report(evaluate(f, tasks, n=a.n, concurrency=a.concurrency),
                        a.price_in, a.price_out, label=label) for label, f in pair)
    print(render(base, var, order=[t.name for t in tasks], runs_per_task=a.n,
                 date=datetime.date.today().isoformat(), model=a.model))
    print()
    print(compare(base, var))


if __name__ == "__main__":
    main()
