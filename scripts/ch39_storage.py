#!/usr/bin/env python3
"""Section 39.3.4: what a 200-step run writes, and what resuming it costs.

    python3 scripts/ch39_storage.py [--steps 200] [--message 500] [--result 6500]

Drives the real kernel (ref/durable.py on ref/store.py) through a scripted
run of --steps steps. Each step is one model call whose reply is about
--message bytes and asks for one read; each read returns --result bytes,
different every time. Nothing here is estimated from a formula: the byte
counts are the lengths of what the store was asked to write, and the
timings are wall clock for load() and resume() on the finished log.

Rows:
  full state every step         what you get by serialising the state WITH its
                                messages once per step (the naive design;
                                computed alongside the real run)
  event log, inline             the event log if observations were stored in it
  event log, by reference       the event log as the store keeps it, plus the
                                blob store, plus snapshots at each interval
"""
import argparse
import json
import pathlib
import statistics
import sys
import time

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import model, fakes                                             # noqa: E402
import durable                                                  # noqa: E402
from durable import (Config, Deps, Effect, Gateway, RunState, RunStatus, SimplePolicy,
                     ToolPlane, load, rebuild_messages, resume)                  # noqa: E402
from store import SqliteStateStore, dumps                       # noqa: E402
from tools import Tool, ToolRegistry                            # noqa: E402
from policies import from_transcript                            # noqa: E402


def build(steps: int, message: int, result: int, snapshot_every: int):
    model.clear_routes()

    def fetch(page: int) -> str:
        line = f"page {page}: " + "lorem ipsum dolor sit amet " * 4
        return "\n".join(f"{i:04d} {line}" for i in range(result // (len(line) + 6)))

    registry = ToolRegistry([Tool("fetch", "Read a page.",
                                  {"type": "object", "properties": {"page": {"type": "integer"}}},
                                  fetch)])
    tools = ToolPlane(registry, effects={"fetch": Effect(Effect.READ)})

    def policy(messages):
        n = len([m for m in messages if m["role"] == "assistant"])
        if n >= steps:
            return fakes.response(content="done")
        r = fakes.response(content="x" * (message - 120), calls=[("fetch", {"page": n})])
        r["choices"][0]["message"]["tool_calls"][0]["id"] = f"call_{n}"
        return r

    fakes.use(fakes.PolicyTransport(from_transcript(policy)), prefix="fake")
    store = SqliteStateStore()
    limits = {"steps": steps + 10, "input_tokens": 10 ** 12, "seconds": 10 ** 9}
    deps = Deps(store=store, tools=tools, gateway=Gateway("fake"),
                policy=SimplePolicy(tools, limits=limits),
                cfg=Config(snapshot_every=snapshot_every))
    return store, deps


def run(steps, message, result, snapshot_every):
    store, deps = build(steps, message, result, snapshot_every)
    store.create(RunState.new("r", goal="read everything", principal="p"))
    ctx = resume(store, store.claim_next("w", ttl_s=10 ** 6), "w", deps)
    kernel, full, inline = deps.kernel, 0, 0
    while ctx.state.status is RunStatus.RUNNING:
        ctx = kernel.advance(ctx)
        if ctx.state.machine is not durable.S.EXECUTING_TOOLS:     # once per step
            full += len(dumps(ctx.state)) + len(dumps(ctx.messages))
    for e in store.events("r"):
        inline += len(dumps(e.payload)) + len(e.kind) + 24
        if e.kind == "tool_result":
            inline += len(store.blobs.get(e.payload["sha256"]))
    assert ctx.state.status is RunStatus.COMPLETED, ctx.state.note
    return store, deps, full, inline


def timed(fn, repeat=7):
    out = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t0) * 1000)
    return statistics.median(out)


def human(n: float) -> str:
    return f"{n / 1e6:.2f} MB" if n >= 1e6 else f"{n / 1e3:.0f} KB"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--message", type=int, default=500)
    ap.add_argument("--result", type=int, default=6500)
    a = ap.parse_args()

    rows, timing = [], []
    for every in (1, 25, 100, 10 ** 9):
        store, deps, full, inline = run(a.steps, a.message, a.result, every)
        w = store.written
        label = "never" if every > 10 ** 6 else str(every)
        rows.append((label, w["events"], w["snapshots"], w["blobs"], full, inline))
        if 1 < every < 10 ** 6:
            # Time the worst case for this interval: the newest snapshot is
            # a full interval behind the log.
            newest = store.latest_snapshot("r")[1]
            store.db.execute("DELETE FROM run_snapshots WHERE seq = ?", (newest,))
        t_load = timed(lambda: load(store, "r"))
        state = load(store, "r")
        t_msgs = timed(lambda: rebuild_messages(store.events("r"), state))
        replayed = len(store.events_since("r", store.latest_snapshot("r")[1]))
        timing.append((label, replayed, t_load, t_msgs))

    _, events, _, blobs, full, inline = rows[-1]
    n_events = len(store.events("r"))
    print(f"{a.steps} steps, {n_events} events; reply ~{a.message} B, read ~{a.result} B; "
          f"python {sys.version.split()[0]}, SQLite in memory\n")
    print(f"{'strategy':<44}{'written':>12}")
    print(f"{'full state, with messages, every step':<44}{human(full):>12}")
    print(f"{'event log, observations inline':<44}{human(inline):>12}")
    print(f"{'event log, observations by reference':<44}{human(events):>12}"
          f"   (+ {human(blobs)} of blobs)")
    print(f"\n{'snapshot every':<16}{'snapshots':>12}{'log+snapshots':>15}"
          f"{'events replayed':>17}{'load() ms':>11}{'messages ms':>13}")
    per_event = timing[-1][2] / max(1, timing[-1][1]) * 1000
    for (label, ev, snap, _, _, _), (_, replayed, t_load, t_msgs) in zip(rows, timing):
        print(f"{label:<16}{human(snap):>12}{human(ev + snap):>15}{replayed:>17}"
              f"{t_load:>11.2f}{t_msgs:>13.2f}")
    print(f"\nreplay costs about {per_event:.0f} microseconds per event")
    print(f"ratio, full state to event log by reference: {full / events:,.0f}x")


if __name__ == "__main__":
    main()
