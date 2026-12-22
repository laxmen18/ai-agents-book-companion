"""audit.py: the audit log (section 101.7).

Durable before return: `append` returns only when the record is committed
in two stores (two zones in production), and raises if it cannot, which
stops effectful actions (section 96.4.3). Each product's records form a
hash chain, so editing an old record breaks every link after it; once a
day each chain's head is written to a write-once store outside the
platform's control (anchoring). The compliance queries of section 101.7.1
are functions over the same rows.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import statistics
import threading
import time
from collections import defaultdict
from dataclasses import dataclass


class AuditUnavailable(Exception):
    pass


COLUMNS = ("seq", "product", "at", "kind", "body", "prev", "hash")


class _Zone:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute("CREATE TABLE IF NOT EXISTS audit (seq INTEGER, product TEXT, at REAL, "
                        "kind TEXT, body TEXT, prev TEXT, hash TEXT, PRIMARY KEY (product, seq))")
        self.up = True

    def write(self, row: tuple) -> None:
        if not self.up:
            raise sqlite3.OperationalError("zone down")
        self.db.execute("INSERT INTO audit VALUES (?,?,?,?,?,?,?)", row)


def _link(prev: str, product: str, seq: int, at: float, kind: str, body: str) -> str:
    return hashlib.sha256(f"{prev}|{product}|{seq}|{at!r}|{kind}|{body}".encode()).hexdigest()


class AuditLog:
    def __init__(self, zones: tuple[str, str] = (":memory:", ":memory:"), clock=time.time):
        self.zones = [_Zone(z) for z in zones]
        self.clock = clock
        self.lock = threading.Lock()
        self.heads: dict[str, tuple[int, str]] = {}
        self.anchors: list[tuple[float, str, int, str]] = []     # write-once, off-platform

    def append(self, kind: str, *, product: str, **fields) -> str:
        with self.lock:
            seq, prev = self.heads.get(product, (0, "genesis"))
            seq += 1
            at = self.clock()
            body = json.dumps(fields, sort_keys=True, default=str)
            h = _link(prev, product, seq, at, kind, body)
            row = (seq, product, at, kind, body, prev, h)
            written = []
            try:
                for z in self.zones:                       # both zones, or it did not happen
                    z.write(row)
                    written.append(z)
            except sqlite3.Error as e:
                for z in written:
                    z.db.execute("DELETE FROM audit WHERE product=? AND seq=?", (product, seq))
                raise AuditUnavailable(str(e)) from e
            self.heads[product] = (seq, h)
            return h

    def rows(self, product: str | None = None, zone: int = 0) -> list[dict]:
        q = "SELECT * FROM audit" + (" WHERE product=?" if product else "") + \
            " ORDER BY product, seq"
        rs = self.zones[zone].db.execute(q, (product,) if product else ()).fetchall()
        out = []
        for r in rs:
            d = dict(zip(COLUMNS, r))
            d.update(json.loads(d["body"]))
            out.append(d)
        return out

    def verify(self, product: str, zone: int = 0) -> int | None:
        """The first sequence number whose link does not hold, or None."""
        prev = "genesis"
        for seq, p, at, kind, body, prv, h in self.zones[zone].db.execute(
                "SELECT * FROM audit WHERE product=? ORDER BY seq", (product,)):
            if prv != prev or _link(prev, p, seq, at, kind, body) != h:
                return seq
            prev = h
        anchored = [a for a in self.anchors if a[1] == product]
        if anchored:
            _, _, aseq, ahash = anchored[-1]
            row = self.zones[zone].db.execute("SELECT hash FROM audit WHERE product=? AND seq=?",
                                              (product, aseq)).fetchone()
            if row is None or row[0] != ahash:
                return aseq
        return None

    def anchor(self) -> int:
        """Write each chain's head to the write-once store (daily)."""
        for product, (seq, h) in self.heads.items():
            self.anchors.append((self.clock(), product, seq, h))
        return len(self.heads)


# -- section 101.7.1's three questions ------------------------------------------------------
def effectful_actions(log: AuditLog, product: str, service: str, since: float, until: float):
    return [r for r in log.rows(product) if r["kind"] == "policy.decision"
            and r.get("effect_class") != "read" and r.get("target_service") == service
            and since <= r["at"] < until]


def acted_after_revocation(log: AuditLog, revocations: list[tuple[str, str, float]]):
    """Should return nothing: a run acting for a principal after that principal
    lost a permission the action needed."""
    out = []
    for r in log.rows():
        if r["kind"] != "policy.decision" or r.get("decision") not in ("allow", "allow_and_record",
                                                                       "approved"):
            continue
        for principal, perm, at in revocations:
            if r.get("principal") == principal and perm in (r.get("required_permissions") or []) \
                    and r["at"] > at:
                out.append((r["run_id"], principal, r.get("action"), r["at"], at))
    return out


def fast_approvals(log: AuditLog, *, min_n: int = 20):
    by = defaultdict(list)
    for r in log.rows():
        if r["kind"] == "approval.decision" and not r.get("canary") and r.get("approver"):
            by[r["approver"]].append(r.get("decide_seconds") or 0.0)
    out = [(a, len(s), statistics.median(s), sum(x < 5 for x in s) / len(s))
           for a, s in by.items() if len(s) >= min_n]
    return sorted(out, key=lambda x: -x[3])
