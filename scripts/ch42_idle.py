#!/usr/bin/env python3
"""Section 42.6: what a sleeping run costs.

    python3 scripts/ch42_idle.py [--runs 20000]

Creates runs in an on-disk SQLite database, claims each, suspends it for
three days with a timer, and divides the size of the file by the number of
runs. Nothing is estimated. The figure is for this store and this schema;
the point it makes (a sleeping run is a few rows and no process) does not
depend on either.
"""
import argparse
import os
import pathlib
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

from durable import RunState                                # noqa: E402
from queues import Timers                                   # noqa: E402
from store import SqliteStateStore                          # noqa: E402

GOAL = ("Reconcile the March invoices for the customer against the ledger and wait for "
        "the finance lead to approve the three adjustments before posting them.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=20_000)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "runs.db")
        store = SqliteStateStore(path, install_blobs=False)
        timers = Timers(store)
        empty = os.path.getsize(path)
        t0 = time.perf_counter()
        store.db.execute("BEGIN")
        store._atomic = _no_tx(store)           # one transaction for the bulk load
        for i in range(a.runs):
            rid = f"run_{i:08d}"
            store.create(RunState.new(rid, goal=GOAL, principal="finance-bot"), tenant="acme")
            store.claim_next("w", ttl_s=60, run_id=rid)
            store.yield_run(rid, "w", not_before=3 * 86400)      # asleep for three days
            timers.set(f"t_{i:08d}", rid, time.time() + 3 * 86400, "reminder")
        store.db.execute("COMMIT")
        store.db.execute("VACUUM")
        loaded = time.perf_counter() - t0
        size = os.path.getsize(path) - empty
        tables = {}
        for name in ("runs", "run_events", "timers"):
            try:
                tables[name] = store.db.execute(
                    "SELECT SUM(pgsize) FROM dbstat WHERE name=?", (name,)).fetchone()[0]
            except Exception:
                tables = {}
                break
        t0 = time.perf_counter()
        due = timers.sweep(limit=500)
        swept = (time.perf_counter() - t0) * 1000
        per = size / a.runs
        print(f"{a.runs:,} sleeping runs: {size / 1e6:.1f} MB on disk, {per:,.0f} bytes each "
              f"(loaded in {loaded:.1f} s)")
        if tables:
            print("  of which, per run: " + ", ".join(
                f"{k} {v / a.runs:,.0f} B" for k, v in tables.items() if v))
        print(f"  a million: {per * 1e6 / 1e9:.2f} GB, and no worker")
        print(f"  a sweep that finds nothing due ({len(due)} fired): {swept:.2f} ms")


def _no_tx(store):
    from contextlib import contextmanager

    @contextmanager
    def atomic():
        with store.lock:
            yield
    return atomic


if __name__ == "__main__":
    main()
