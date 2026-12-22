#!/usr/bin/env python3
"""Section 43.6: what the invariant check and the recovery path cost.

    python3 scripts/ch43_recover.py [--steps 200]

Builds the 200-step run of section 39.3.4 on the real kernel and store,
then times, on the finished log:

    check_invariants(state)     what every transition pays
    fold(log)                   the state from the whole log, no snapshot
    recover()                   after the newest snapshot has been truncated
    audit()                     load, fold, compare

Timings are wall clock on whatever machine runs this, the median of seven.
The counts are exact.
"""
import argparse
import importlib.util
import pathlib
import statistics
import sys
import time

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

from durable import load                                    # noqa: E402
from reliability import audit, check_invariants, fold, readable_events, recover   # noqa: E402

spec = importlib.util.spec_from_file_location("ch39_storage", HERE / "scripts" / "ch39_storage.py")
ch39 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ch39)


def timed(fn, repeat=7):
    out = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        out.append((time.perf_counter() - t0) * 1000)
    return statistics.median(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--steps", type=int, default=200)
    a = ap.parse_args()
    store, deps, _, _ = ch39.run(a.steps, 500, 6500, 25)
    state = load(store, "r")
    events, _ = readable_events(store, "r")
    n = 2_000
    t0 = time.perf_counter()
    for _ in range(n):
        check_invariants(state)
    per_check = (time.perf_counter() - t0) / n * 1e6
    t_read = timed(lambda: readable_events(store, "r"))
    t_fold = timed(lambda: fold("r", events))
    t_audit = timed(lambda: audit(store, "r"))

    def break_and_recover():
        store.put_snapshot(load(store, "r"))
        store.db.execute("UPDATE run_snapshots SET state = substr(state, 1, 60) WHERE run_id='r' "
                         "AND seq = (SELECT MAX(seq) FROM run_snapshots WHERE run_id='r')")
        store.db.execute("DELETE FROM run_events WHERE run_id='r' AND kind='recovered'")
        store.db.execute("UPDATE runs SET seq=(SELECT MAX(seq) FROM run_events WHERE run_id='r') "
                         "WHERE run_id='r'")
        t0 = time.perf_counter()
        recover("r", store)
        return (time.perf_counter() - t0) * 1000
    t_recover = statistics.median(break_and_recover() for _ in range(7))

    print(f"{a.steps} steps, {len(events)} events; python {sys.version.split()[0]}, "
          f"SQLite in memory\n")
    print(f"check_invariants(state)        {per_check:8.1f} microseconds")
    print(f"read and decode the log        {t_read:8.2f} ms")
    print(f"fold(log)                      {t_fold:8.2f} ms   "
          f"({t_fold / len(events) * 1000:.0f} microseconds an event)")
    print(f"recover(), snapshot truncated  {t_recover:8.2f} ms   (first candidate accepted)")
    print(f"audit()                        {t_audit:8.2f} ms")


if __name__ == "__main__":
    main()
