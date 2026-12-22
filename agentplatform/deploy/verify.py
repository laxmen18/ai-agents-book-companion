"""verify.py: what a chaos run must leave behind (section 104.4).

    python3 -m agentplatform.deploy.verify RUN_IDS_FILE --store PATH \
        --no-lost-steps --no-duplicate-effects --all-terminal --max-resume-p99 30

No lost steps: each run's event sequence numbers are contiguous from 1.
No duplicate effects: no idempotency key recorded twice for a run, and, when
the far side's own counts are given, no key acted on twice. All terminal:
every run ended. Resume p99: from a reclaim to that run's next transition.
"""
from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys

TERMINAL = {"answered", "failed", "cancelled", "budget_exhausted"}


def check(db: sqlite3.Connection, run_ids: list[str], *, world: dict | None = None,
          max_resume_p99: float | None = None, all_terminal: bool = True) -> list[str]:
    problems, resumes = [], []
    for rid in run_ids:
        rows = db.execute("SELECT seq, kind, at FROM run_events WHERE run_id=? ORDER BY seq",
                          (rid,)).fetchall()
        seqs = [r[0] for r in rows]
        if seqs != list(range(1, len(seqs) + 1)):
            problems.append(f"{rid}: lost or repeated steps {seqs}")
        keys = [k for (k,) in db.execute("SELECT idempotency_key FROM run_effects WHERE run_id=?",
                                         (rid,))]
        if len(keys) != len(set(keys)):
            problems.append(f"{rid}: an effect recorded twice")
        m = db.execute("SELECT machine FROM runs WHERE run_id=?", (rid,)).fetchone()
        if all_terminal and (m is None or m[0] not in TERMINAL):
            problems.append(f"{rid}: not terminal ({m[0] if m else 'missing'})")
        claims = [i for i, r in enumerate(rows) if r[1] == "claimed"]
        for i in claims[1:]:                       # every claim after the first is a resume
            nxt = next((r for r in rows[i + 1:] if r[1] not in ("claimed", "noop")), None)
            if nxt:
                resumes.append(nxt[2] - rows[i][2])
    if world:
        problems += [f"effect {k[:12]} acted on {n} times" for k, n in world.items() if n > 1]
    if max_resume_p99 is not None and resumes:
        p99 = sorted(resumes)[int(0.99 * (len(resumes) - 1))]
        if p99 > max_resume_p99:
            problems.append(f"resume p99 {p99:.1f}s over {max_resume_p99}s")
    return problems


def main(argv=None) -> int:
    a = argparse.ArgumentParser()
    a.add_argument("run_ids")
    a.add_argument("--store", required=True)
    a.add_argument("--no-lost-steps", action="store_true")
    a.add_argument("--no-duplicate-effects", action="store_true")
    a.add_argument("--all-terminal", action="store_true")
    a.add_argument("--max-resume-p99", type=float)
    args = a.parse_args(argv)
    ids = [l.strip() for l in open(args.run_ids) if l.strip()]
    problems = check(sqlite3.connect(args.store), ids, max_resume_p99=args.max_resume_p99,
                     all_terminal=args.all_terminal)
    for p in problems:
        print(p)
    print(f"{len(ids)} runs checked; {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
