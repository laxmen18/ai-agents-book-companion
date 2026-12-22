"""graphrun.py: a graph run, made durable. Sections 40.5 and 40.6.

graph.py decides; this file records. One transition of a graph run is:

    advance()   decide what finished, what is turned, what starts
    commit      one transaction: the fenced run row, the tick's events,
                the node rows that changed, the artifacts that appeared
    start()     only now, so that "in flight" is on disk before any node
                touches the world (section 39.3.1's intent, one level up)

The structure of the graph is not in the tables. It is the `graph_created`
event plus every `graph_mutated` event, replayed (section 40.3). The tables
hold execution state over it.

The store is Chapter 39's (store.py); this adds four tables to the same
database and uses the same lease, the same fence and the same kill switch.
"""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, replace
from typing import Any

import durable
from durable import (ArtifactRef, Capability, ConcurrentModification, Event, Lease, Resume,
                     RunState, RunStatus, apply_event, checkpoint_hook, load, now)
from graph import (ArtifactIndex, ArtifactStore, GraphConfig, GraphDeps, GraphExecutor,
                   GraphState, LoopState, Outcome, WorkerPool, canonical_json,
                   rebuild_graph, reconcile_graph, validate_loops)
from taskgraph import TaskGraph

GRAPH_SCHEMA = """
CREATE TABLE IF NOT EXISTS graph_nodes (
    run_id       TEXT NOT NULL,
    node_id      TEXT NOT NULL,
    status       TEXT NOT NULL,      -- in_flight|done|failed|skipped|needs_human|approved
    attempts     INTEGER NOT NULL DEFAULT 0,
    rounds       INTEGER NOT NULL DEFAULT 0,
    content_key  TEXT,               -- section 40.6.1: stored when it ran
    started_at   REAL,
    finished_at  REAL,
    outcome      TEXT,               -- small; the artifacts are references
    child_run_id TEXT,               -- section 40.5
    PRIMARY KEY (run_id, node_id)
);

CREATE TABLE IF NOT EXISTS graph_artifacts (
    run_id      TEXT NOT NULL,
    name        TEXT NOT NULL,
    produced_by TEXT NOT NULL,       -- node_id
    uri         TEXT NOT NULL,       -- blob store
    sha256      TEXT NOT NULL,
    bytes       INTEGER NOT NULL,
    PRIMARY KEY (run_id, name)
);

CREATE TABLE IF NOT EXISTS artifact_index (
    content_key TEXT NOT NULL,
    name        TEXT NOT NULL,
    uri         TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    bytes       INTEGER NOT NULL,
    PRIMARY KEY (content_key, name)
);

CREATE TABLE IF NOT EXISTS effect_index (
    content_key TEXT PRIMARY KEY,
    run_id      TEXT NOT NULL,       -- the first run that did this work
    at          REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS run_parents (
    run_id         TEXT PRIMARY KEY,
    parent_run_id  TEXT NOT NULL,
    parent_node_id TEXT NOT NULL,
    tools          TEXT NOT NULL,    -- what the parent delegated (section 23.2.2)
    resources      TEXT NOT NULL,
    limits         TEXT NOT NULL,
    expires_at     REAL NOT NULL
);
"""

KILL_POINTS = [
    "before_graph_commit",
    "after_graph_commit_before_start",   # in flight on disk, nothing started
    "after_start",                       # started; the outcome will be lost
]

PARENT_WAKE_PRIORITY = 100


def children_key(run_id: str) -> str:
    return f"children:{run_id}"


# ---------------------------------------------------------------------------
# Artifacts written by pool threads, made durable by the tick that records them
# ---------------------------------------------------------------------------

class StagedBlobs:
    """Nodes run in pool threads; the database belongs to the tick. A
    node's output is staged here, in memory and under a lock, and written
    to the blob table by the commit that records the node as done. A crash
    in between loses the staged value together with the outcome that
    referred to it, which is consistent."""

    def __init__(self, blobs):
        self.blobs = blobs
        self._staged: dict[str, str] = {}
        self._lock = threading.Lock()

    def put(self, text: str) -> str:
        key = durable.sha256(text.encode()).hexdigest()
        with self._lock:
            self._staged.setdefault(key, text)
        return key

    def get(self, key: str | None) -> str | None:
        with self._lock:
            text = self._staged.get(key)
        return text if text is not None else self.blobs.get(key)

    def flush(self, keys) -> None:
        for key in keys:
            with self._lock:
                text = self._staged.pop(key, None)
            if text is not None:
                self.blobs.put(text)


class SqliteArtifactIndex(ArtifactIndex):
    """The index of section 40.6.1 in the database. record() only stages;
    the tick's commit writes, so a key is never indexed for an outcome
    that was not recorded."""

    def __init__(self, store):
        self.store = store
        self.pending: dict[str, dict[str, ArtifactRef]] = {}
        self.pending_effects: dict[str, str] = {}

    def effect_done_by(self, key: str) -> str | None:
        if key in self.pending_effects:
            return self.pending_effects[key]
        row = self.store.db.execute("SELECT run_id FROM effect_index WHERE content_key=?",
                                    (key,)).fetchone()
        return row[0] if row else None

    def record_effect(self, key: str, run_id: str) -> None:
        self.pending_effects.setdefault(key, run_id)

    def lookup(self, key: str) -> dict[str, ArtifactRef] | None:
        if key in self.pending:
            return self.pending[key]
        rows = self.store.db.execute(
            "SELECT name, uri, sha256, bytes FROM artifact_index WHERE content_key=?",
            (key,)).fetchall()
        return {r[0]: ArtifactRef(*r) for r in rows} or None

    def record(self, key: str, artifacts: dict[str, ArtifactRef]) -> None:
        if artifacts:
            self.pending[key] = dict(artifacts)


# ---------------------------------------------------------------------------
# The tables
# ---------------------------------------------------------------------------

class GraphStore:
    def __init__(self, store):
        self.store = store
        store.db.executescript(GRAPH_SCHEMA)

    # -- creation ---------------------------------------------------------------
    def create(self, run_id: str, g: TaskGraph, *, goal: str = "", principal: str = "",
               priority: int = 0) -> str:
        if problems := validate_loops(g):
            # Section 40.2: a loop nobody can argue terminates does not run.
            raise ValueError("not accepted for execution: " + "; ".join(problems))
        self.store.create(RunState.new(run_id, goal=goal or g.nodes[g.root].goal,
                                       principal=principal), priority=priority)
        with self.store._atomic():
            self.store.db.execute("UPDATE runs SET seq=2 WHERE run_id=?", (run_id,))
            self.store._insert_events(run_id, [Event("graph_created", now(),
                                                     {"graph": json.loads(g.to_json())}, 2)])
        return run_id

    def is_graph(self, run_id: str) -> bool:
        return self.store.db.execute(
            "SELECT 1 FROM run_events WHERE run_id=? AND kind='graph_created'",
            (run_id,)).fetchone() is not None

    # -- reading ----------------------------------------------------------------
    def load(self, run_id: str) -> tuple[TaskGraph, GraphState]:
        g = rebuild_graph(self.store.events(run_id))
        gs = GraphState(run_id)
        for (nid, status, attempts, rounds, key, outcome, child) in self.store.db.execute(
                "SELECT node_id, status, attempts, rounds, content_key, outcome, child_run_id "
                "FROM graph_nodes WHERE run_id=?", (run_id,)):
            extra = json.loads(outcome) if outcome else {}
            if status == "needs_human":
                gs.needs_human[nid] = extra.get("why", "")
            elif status == "approved":
                gs.approved.add(nid)
            elif status in ("done", "failed", "skipped", "in_flight"):
                getattr(gs, status).add(nid)
            if attempts:
                gs.attempts[nid] = attempts
            if rounds:
                gs.rounds[nid] = rounds
            if key:
                gs.keys[nid] = key
            if child and status == "in_flight":
                gs.children[nid] = child
            if extra.get("error"):
                gs.errors[nid] = extra["error"]
            if extra.get("cost"):
                gs.cost[nid] = extra["cost"]
            if "loop" in extra:
                gs.loop_state[nid] = LoopState(**extra["loop"])
        for name, uri, sha, size in self.store.db.execute(
                "SELECT name, uri, sha256, bytes FROM graph_artifacts WHERE run_id=?",
                (run_id,)):
            gs.artifacts[name] = ArtifactRef(name, uri, sha, size)
        return g, gs

    def image(self, g: TaskGraph, gs: GraphState) -> dict:
        """What the tables should hold for this state: one tuple per node
        that has a status, one per artifact. Comparing two images is how a
        commit writes only what a tick changed."""
        rows: dict[Any, tuple] = {}
        ids = (gs.done | gs.failed | gs.skipped | gs.in_flight | gs.needs_human.keys()
               | gs.loop_state.keys() | gs.attempts.keys() | gs.approved)
        for nid in ids:
            status = ("needs_human" if nid in gs.needs_human else
                      "in_flight" if nid in gs.in_flight else
                      "failed" if nid in gs.failed else
                      "skipped" if nid in gs.skipped else
                      "done" if nid in gs.done else
                      "approved" if nid in gs.approved else "pending")
            extra = {}
            if nid in gs.errors:
                extra["error"] = gs.errors[nid]
            if gs.cost.get(nid):
                extra["cost"] = round(gs.cost[nid], 6)
            if nid in gs.needs_human:
                extra["why"] = gs.needs_human[nid]
            if nid in gs.loop_state:
                extra["loop"] = vars(gs.loop_state[nid])
            rows[("node", nid)] = (status, gs.attempts.get(nid, 0), gs.rounds.get(nid, 0),
                                   gs.keys.get(nid), canonical_json(extra) if extra else None,
                                   gs.children.get(nid))
        producer = {a.name: n.id for n in g.nodes.values() if n.kind == "primitive"
                    for a in n.produces}
        for name, ref in gs.artifacts.items():
            rows[("artifact", name)] = (producer.get(name, ""), ref.uri, ref.sha256, ref.bytes)
        return rows

    # -- writing ----------------------------------------------------------------
    def commit(self, state: RunState, lease: Lease, events: list[tuple[str, dict]],
               g: TaskGraph, gs: GraphState, before: dict, *,
               status: RunStatus, resume: Resume | None = None, note: str | None = None,
               blobs: StagedBlobs | None = None,
               index: SqliteArtifactIndex | None = None) -> tuple[RunState, dict]:
        """One transition of a graph run, in one transaction."""
        t, seq, out = now(), state.seq, []
        for kind, payload in events:
            seq += 1
            out.append(Event(kind, t, payload, seq))
        if status is not state.status or resume != state.resume:
            seq += 1
            sets: dict[str, Any] = {"status": status, "resume": resume}
            if note is not None:
                sets["note"] = note
            if status is RunStatus.SUSPENDED:
                sets["suspended_at"] = t
            out.append(Event("graph_settled", t, {"set": sets}, seq))
        after = self.image(g, gs)
        changed = {k: v for k, v in after.items() if before.get(k) != v}
        gone = [k for k in before if k not in after]
        if not out and not changed and not gone:
            return state, before
        if blobs is not None:               # outside the transaction: idempotent
            blobs.flush(v[2] for k, v in changed.items() if k[0] == "artifact")
        rid = state.run_id
        with self.store._atomic():
            n = self.store.db.execute(
                "UPDATE runs SET status=?, seq=?, resume_at=?, resume_key=?, updated_at=? "
                "WHERE run_id=? AND seq=? AND worker_id=?",
                (status.value, seq, resume.at if resume else None,
                 resume.key if resume else None, t, rid, state.seq, lease.worker_id)).rowcount
            if n != 1:
                raise ConcurrentModification(rid, expected_seq=state.seq)
            self.store._insert_events(rid, out)
            for (what, key), v in changed.items():
                if what == "node":
                    self.store.db.execute(
                        "INSERT INTO graph_nodes (run_id, node_id, status, attempts, rounds, "
                        " content_key, outcome, child_run_id, started_at, finished_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT (run_id, node_id) DO UPDATE SET status=excluded.status, "
                        " attempts=excluded.attempts, rounds=excluded.rounds, "
                        " content_key=excluded.content_key, outcome=excluded.outcome, "
                        " child_run_id=excluded.child_run_id, "
                        " started_at=COALESCE(excluded.started_at, graph_nodes.started_at), "
                        " finished_at=excluded.finished_at",
                        (rid, key, *v, t if v[0] == "in_flight" else None,
                         t if v[0] in ("done", "failed", "skipped") else None))
                else:
                    self.store.db.execute(
                        "INSERT OR REPLACE INTO graph_artifacts "
                        "(run_id, name, produced_by, uri, sha256, bytes) VALUES (?,?,?,?,?,?)",
                        (rid, key, *v))
            for what, key in gone:
                table, col = (("graph_nodes", "node_id") if what == "node"
                              else ("graph_artifacts", "name"))
                self.store.db.execute(f"DELETE FROM {table} WHERE run_id=? AND {col}=?",
                                      (rid, key))
            for key, by in (index.pending_effects if index else {}).items():
                self.store.db.execute("INSERT OR IGNORE INTO effect_index "
                                      "(content_key, run_id, at) VALUES (?,?,?)", (key, by, t))
            for key, artifacts in (index.pending if index else {}).items():
                for ref in artifacts.values():
                    self.store.db.execute(
                        "INSERT OR REPLACE INTO artifact_index "
                        "(content_key, name, uri, sha256, bytes) VALUES (?,?,?,?,?)",
                        (key, ref.name, ref.uri, ref.sha256, ref.bytes))
        if index:
            index.pending.clear()
            index.pending_effects.clear()
        for e in out:
            state = apply_event(state, e)
        return state, after

    # -- a person settles a node nothing else could (section 40.6) -----------------
    def settle(self, run_id: str, node_id: str, happened: bool,
               artifacts: dict[str, Any] | None = None) -> None:
        """Record what a person found, and make the run claimable. 'It
        happened' marks the node done, with whatever it should have
        produced; 'it did not' puts it back to be run."""
        if happened:
            self.store.db.execute(
                "UPDATE graph_nodes SET status='done', rounds=rounds+1, finished_at=? "
                "WHERE run_id=? AND node_id=? AND status='needs_human'",
                (now(), run_id, node_id))
            for name, value in (artifacts or {}).items():
                text = canonical_json(value)
                sha = self.store.blobs.put(text)
                self.store.db.execute(
                    "INSERT OR REPLACE INTO graph_artifacts "
                    "(run_id, name, produced_by, uri, sha256, bytes) VALUES (?,?,?,?,?,?)",
                    (run_id, name, node_id, f"blob:{sha}", sha, len(text)))
        else:
            self.store.db.execute(
                "UPDATE graph_nodes SET status='approved', outcome=NULL "
                "WHERE run_id=? AND node_id=? AND status='needs_human'", (run_id, node_id))
        self.store.release(run_id)

    # -- parents and children (section 40.5) ---------------------------------------
    def link(self, run_id: str, parent_run_id: str, parent_node_id: str,
             capability: Capability, limits: dict) -> None:
        self.store.db.execute(
            "INSERT OR IGNORE INTO run_parents (run_id, parent_run_id, parent_node_id, tools, "
            " resources, limits, expires_at) VALUES (?,?,?,?,?,?,?)",
            (run_id, parent_run_id, parent_node_id, json.dumps(sorted(capability.tools)),
             json.dumps(sorted(capability.resources)), json.dumps(limits),
             capability.expires_at))

    def parent_of(self, run_id: str) -> dict | None:
        row = self.store.db.execute(
            "SELECT parent_run_id, parent_node_id, tools, resources, limits, expires_at "
            "FROM run_parents WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        return {"run_id": row[0], "node_id": row[1], "tools": frozenset(json.loads(row[2])),
                "resources": frozenset(json.loads(row[3])), "limits": json.loads(row[4]),
                "expires_at": row[5]}

    def exists(self, run_id: str) -> bool:
        return self.store.db.execute("SELECT 1 FROM runs WHERE run_id=?",
                                     (run_id,)).fetchone() is not None

    def children_of(self, run_id: str) -> list[str]:
        return [r[0] for r in self.store.db.execute(
            "SELECT run_id FROM run_parents WHERE parent_run_id=? ORDER BY run_id", (run_id,))]

    def request_cancel(self, run_id: str, reason: str) -> dict[str, str]:
        """Cancel a run and everything it spawned, through one path (18.3):
        the parent knows its children because it recorded them before they
        existed. Returns what each run was left as; a run that a worker
        holds says 'running' and stops when that worker reaches a boundary."""
        left = {run_id: self.store.request_cancel(run_id, reason)}
        for child in self.children_of(run_id):
            left.update(self.request_cancel(child, f"parent {run_id} was cancelled: {reason}"))
        return left

    def wake_parent(self, child_run_id: str) -> str | None:
        """Called from a child's terminal transition. The parent is not sent
        the outcome; it is woken, and it reads the child's row itself."""
        parent = self.parent_of(child_run_id)
        if parent is None:
            return None
        self.store.db.execute(
            "UPDATE runs SET resume_at=?, priority=MAX(priority, ?) "
            "WHERE run_id=? AND status='suspended' AND resume_key=?",
            (now(), PARENT_WAKE_PRIORITY, parent["run_id"], children_key(parent["run_id"])))
        return parent["run_id"]


# ---------------------------------------------------------------------------
# Children
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ChildView:
    """What a parent may know about a child: how it ended and what it
    handed back. Not its messages, not its artifacts."""
    run_id: str
    status: RunStatus
    answer: str | None
    failure_reason: str
    cost_usd: float = 0.0

    @property
    def terminal(self) -> bool:
        return self.status in (RunStatus.COMPLETED, RunStatus.FAILED, RunStatus.CANCELLED)

    @property
    def completed(self) -> bool:
        return self.status is RunStatus.COMPLETED


class Runtime:
    """Creates child runs and reads how they ended. A child here is an
    agent run on Chapter 39's kernel; nothing in the parent depends on
    that, and a child that was itself a graph run would be read the same
    way."""

    def __init__(self, gstore: GraphStore, agent_deps=None, usd_per_step: float = 0.04):
        self.gstore, self.store = gstore, gstore.store
        self.agent_deps = agent_deps            # durable.Deps for agent children
        self.usd_per_step = usd_per_step

    def create_run(self, *, run_id: str, task: str, parent_run_id: str, parent_node_id: str,
                   capability: Capability, budget_share: float) -> str:
        if self.gstore.exists(run_id):
            return run_id                       # created before a crash; same child
        limits = {k: v * budget_share for k, v in capability.limits.items()
                  if isinstance(v, (int, float))}
        self.store.create(RunState.new(run_id, goal=task, principal=capability.principal))
        self.gstore.link(run_id, parent_run_id, parent_node_id, capability, limits)
        return run_id

    def get(self, run_id: str) -> ChildView:
        if not self.gstore.exists(run_id):
            return ChildView(run_id, RunStatus.CREATED, None, "")
        state = load(self.store, run_id)
        return ChildView(run_id, state.status, state.answer, state.note or state.status.value,
                         cost_usd=state.step * self.usd_per_step)

    def pump(self, worker_id: str = "child-worker") -> int:
        """Run every claimable agent child to its next stop, in this
        process. A deployment has a fleet doing this; a test has a call."""
        n = 0
        while self.agent_deps is not None:
            rid = self._next_child()
            if rid is None:
                break
            state = durable.work(self.agent_deps, worker_id, run_id=rid)
            n += 1
            if state is not None and state.status in (RunStatus.COMPLETED, RunStatus.FAILED,
                                                      RunStatus.CANCELLED):
                self.gstore.wake_parent(rid)
        return n

    def _next_child(self) -> str | None:
        t = now()
        row = self.store.db.execute(
            "SELECT r.run_id FROM runs r JOIN run_parents p ON p.run_id = r.run_id "
            "WHERE r.status='created' OR (r.status='suspended' AND r.resume_at IS NOT NULL "
            " AND r.resume_at <= ?) OR (r.status='running' AND r.lease_expires < ?) "
            "ORDER BY r.created_at LIMIT 1", (t, t)).fetchone()
        return row[0] if row else None


class DelegatingPolicy:
    """Wraps a policy so that a child's capability is what its parent
    delegated and nothing more: re-minted on every resume like any other
    (section 39.2), then narrowed by what run_parents recorded."""

    def __init__(self, policy, gstore: GraphStore):
        self._policy, self._gstore = policy, gstore

    def mint(self, principal: str, run_id: str, *, ttl_s: float) -> Capability:
        cap = self._policy.mint(principal, run_id, ttl_s=ttl_s)
        d = self._gstore.parent_of(run_id)
        if d is None:
            return cap
        return replace(cap, tools=cap.tools & d["tools"],
                       resources=cap.resources & d["resources"] if cap.resources
                       else d["resources"],
                       limits={**cap.limits, **d["limits"]},
                       expires_at=min(cap.expires_at, d["expires_at"]))

    def __getattr__(self, name):
        return getattr(self._policy, name)


# ---------------------------------------------------------------------------
# The worker loop for a graph run
# ---------------------------------------------------------------------------

@dataclass
class GraphRunDeps:
    store: Any                          # SqliteStateStore
    tools: Any                          # durable.ToolPlane
    policy: Any                         # mints the capability on every resume
    pool: WorkerPool
    cfg: GraphConfig
    gstore: GraphStore | None = None
    runtime: Runtime | None = None
    expand: Any = None
    reuse: bool = True                  # consult the artifact index (40.6.1)
    lease_ttl_s: float = durable.LEASE_TTL

    def __post_init__(self):
        self.gstore = self.gstore or GraphStore(self.store)


def status_after(g: TaskGraph, gs: GraphState,
                 starting: list | None = None) -> tuple[RunStatus, Resume | None, str | None]:
    """What the scheduler should think of this run after a tick.

    A run is never suspended on a child in the tick that names the child.
    The child is created after that tick's commit; a crash in between would
    leave a run waiting for a wake-up from a run that does not exist, and a
    suspended run has no lease to expire. So the tick that starts anything
    commits RUNNING, and the next one, with nothing left to start, suspends."""
    if gs.needs_human and not gs.in_flight and gs.stopped:
        why = "; ".join(f"{k}: {v}" for k, v in sorted(gs.needs_human.items()))
        return RunStatus.SUSPENDED, Resume.human(reason=why), None
    if gs.finished(g):
        if g.root in gs.done:
            return RunStatus.COMPLETED, None, None
        failed = "; ".join(f"{k}: {gs.errors.get(k, 'failed')}" for k in sorted(gs.failed))
        return RunStatus.FAILED, None, failed or "the root's criterion was not met"
    if gs.stopped:
        return RunStatus.FAILED, None, gs.stopped
    if gs.in_flight and gs.in_flight <= gs.children.keys() and not starting:
        return RunStatus.SUSPENDED, Resume("children", key=children_key(gs.run_id)), None
    return RunStatus.RUNNING, None, None


def graph_work(deps: GraphRunDeps, worker_id: str, run_id: str | None = None,
               max_ticks: int = 100_000) -> RunState | None:
    """Claim a graph run and tick it until it is no longer RUNNING.

    The discipline is section 39.7's, with the graph executor in the place
    of step(): decide, commit, and only then act."""
    store, gstore = deps.store, deps.gstore
    rid = store.claim_next(worker_id, ttl_s=deps.lease_ttl_s, run_id=run_id)
    if rid is None:
        return None
    state = load(store, rid)
    lease = store.lease_for(rid, worker_id)
    g, gs = gstore.load(rid)
    before = gstore.image(g, gs)

    blobs = StagedBlobs(store.blobs)
    index = SqliteArtifactIndex(store) if deps.reuse else None
    gdeps = GraphDeps(tools=deps.tools, artifacts=ArtifactStore(blobs),
                      capability=deps.policy.mint(state.principal, rid,
                                                  ttl_s=deps.lease_ttl_s),   # re-minted
                      pool=deps.pool, runtime=deps.runtime, index=index, expand=deps.expand)
    executor = GraphExecutor(gdeps, deps.cfg)

    # A previous worker may have died with nodes in flight (section 40.6).
    was_in_flight = sorted(gs.in_flight)
    reconcile_graph(gs, g, gdeps)
    carried = [("graph_reconciled", {"in_flight": was_in_flight})] if was_in_flight else []

    for tick in range(max_ticks):
        if reason := store.cancel_requested(rid):               # section 41.4
            return cancel_graph(deps, executor, state, lease, g, gs, before, reason,
                                blobs=blobs, index=index)
        starting = executor.advance(g, gs)
        events = carried + executor.events + [("node_started", {"node": n.id})
                                              for n in starting]
        carried = []
        status, resume, note = status_after(g, gs, starting)
        checkpoint_hook("before_graph_commit", tick)
        state, before = gstore.commit(state, lease, events, g, gs, before, status=status,
                                      resume=resume, note=note, blobs=blobs, index=index)
        checkpoint_hook("after_graph_commit_before_start", tick)
        executor.start(starting, g, gs)
        checkpoint_hook("after_start", tick)

        if status is RunStatus.SUSPENDED and resume.kind == "children":
            # A child may have finished between our harvest and our commit;
            # its wake found us still RUNNING and did nothing. Look once.
            if any(deps.runtime.get(c).terminal for c in gs.children.values()):
                store.fire(children_key(rid))
        if status is not RunStatus.RUNNING:
            break
        deps.pool.wait(timeout=deps.lease_ttl_s / 3)
        lease = store.renew(lease, ttl_s=deps.lease_ttl_s)
    if state.status in (RunStatus.COMPLETED, RunStatus.FAILED):
        gstore.wake_parent(rid)             # if this run is somebody's node
    return state


def cancel_graph(deps: GraphRunDeps, executor: GraphExecutor, state: RunState, lease: Lease,
                 g: TaskGraph, gs: GraphState, before: dict, reason: str, *,
                 blobs=None, index=None) -> RunState:
    """Stop a graph run. Three tiers, as in section 41.4:

      not started    a node the pool had not begun is taken back
      a read         we stop waiting for it; it is ready again, not done
      an effect      we WAIT for it and record its outcome, because a
                     cancelled run whose ledger does not say what it did
                     is worse than a run that took a second longer to stop

    Then the run is CANCELLED, with the reason, and so are its children."""
    deps.pool.cancel(set(gs.in_flight))
    effects = lambda: {i for i in gs.in_flight - gs.children.keys()
                       if deps.tools.effect_class(g.nodes[i].tool) != durable.Effect.READ}
    events: list[tuple[str, dict]] = []
    while True:
        for node_id, outcome in deps.pool.drain():
            if node_id not in gs.in_flight:
                continue
            if outcome.error == "cancelled before it started":
                gs.reset_to_ready(node_id)
                continue
            gs.apply(node_id, outcome)
            events.append(("node_finished", {"node": node_id, "status": outcome.status,
                                             "error": outcome.error, "key": ""}))
        if not effects():
            break
        deps.pool.wait(timeout=deps.lease_ttl_s / 3)
        lease = deps.store.renew(lease, ttl_s=deps.lease_ttl_s)
    for node_id in list(gs.in_flight):                  # reads, and nodes that are children
        gs.reset_to_ready(node_id)
    state, _ = deps.gstore.commit(state, lease, events, g, gs, before,
                                  status=RunStatus.CANCELLED, note=reason,
                                  blobs=blobs, index=index)
    for child in deps.gstore.children_of(state.run_id):
        deps.gstore.request_cancel(child, f"parent {state.run_id} was cancelled: {reason}")
    deps.gstore.wake_parent(state.run_id)
    return state
