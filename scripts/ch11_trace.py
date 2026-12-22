#!/usr/bin/env python3
"""Reproduce section 11.4.1's annotated trace.

    python3 scripts/ch11_trace.py                       # scripted model, offline
    python3 scripts/ch11_trace.py --endpoint URL --model NAME [--runs 20]

With --endpoint, the hardened agent (ref/agent.py) runs against a real model
behind any endpoint that speaks the chat-completions wire format of
section 9.4.2, with the key in $OPENAI_API_KEY (or --key-env). The scripted
mode needs no network and shows the format; its token counts are estimates
and its model timings are near zero, so it is not a measurement.

The printed trace in the book is marked for replacement with a real run of
this script. With --runs N it also prints the distribution over N runs,
which is what should be quoted rather than any single run.
"""
import argparse
import pathlib
import statistics
import sys

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import model, fakes                                          # noqa: E402
from agent import Agent                                       # noqa: E402
from codebase_tools import make_registry, ORDERS_SERVICE      # noqa: E402
from policies import orders_debugger                          # noqa: E402

TASK = ("The `/orders` endpoint returns 500 when the customer has no billing "
        "address. Find the cause.")
INSTRUCTIONS = ("You answer questions about the repository in the working directory. "
                "Find evidence with the tools before you answer. When you answer, "
                "cite the files and line numbers the answer rests on.")


def detail(span) -> str:
    if span.kind == "model":
        n = span.attributes.get("n_tool_calls", 0)
        return "-> tools" if n else "-> answer"
    args = span.attributes.get("arguments", {})
    return " ".join(f"{k}={v!r}" for k, v in args.items())


def print_trace(result, label: str) -> None:
    print(f"run {result.trace.run_id[:6]} step  kind   name         ms     in     out   detail")
    print("-" * 77)
    for s in result.trace.spans:
        name = (label if s.kind == "model" else s.name)[:11]
        tin = f"{s.input_tokens:,}" if s.kind == "model" else ""
        tout = f"{s.output_tokens:,}" if s.kind == "model" else ""
        print(f"  {s.step:>2}  {s.kind:<6} {name:<11} {s.duration_ms:>6,.0f} "
              f"{tin:>7} {tout:>5}   {detail(s)}")
    print("-" * 77)
    tin, tout = result.trace.total_tokens
    wall = sum(s.duration_ms for s in result.trace.spans) / 1000
    print(f"{result.steps} steps, {wall:.1f} s in spans, {tin:,} input tokens, "
          f"{tout:,} output tokens; stopped: {result.stopped_because}")
    print(f"answer: {result.answer}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint")
    ap.add_argument("--model", default="fake")
    ap.add_argument("--key-env", default="OPENAI_API_KEY")
    ap.add_argument("--runs", type=int, default=1)
    a = ap.parse_args()

    if a.endpoint:
        model.register(a.model, model.ProviderA(), model.http_transport(a.endpoint, a.key_env))
    else:
        fakes.use(fakes.PolicyTransport(orders_debugger), prefix="fake")

    results = []
    for _ in range(a.runs):
        agent = Agent(INSTRUCTIONS, make_registry(ORDERS_SERVICE), a.model)
        results.append(agent.run(TASK))
    print_trace(results[0], a.model)
    if a.runs > 1:
        ok = [r for r in results if r.answer and "format_address" in r.answer]
        steps = [r.steps for r in results]
        tins = [r.trace.total_tokens[0] for r in results]
        print(f"\n{a.runs} runs: {len(ok)} correct; steps median {statistics.median(steps)} "
              f"(min {min(steps)}, max {max(steps)}); input tokens median "
              f"{statistics.median(tins):,.0f}")


if __name__ == "__main__":
    main()
