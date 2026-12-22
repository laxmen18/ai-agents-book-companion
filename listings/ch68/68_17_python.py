"""evalh.store: results in SQLite for local use; the same schema runs on Postgres."""
import json, sqlite3, threading
from .model import RunRecord, Score, EvalTask

SCHEMA = """
CREATE TABLE IF NOT EXISTS eval_task (task_id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS eval_run (
  run_id TEXT, attempt INTEGER, batch_id TEXT, suite TEXT, task_id TEXT,
  seed INTEGER, config_id TEXT, mode TEXT, status TEXT, started_at REAL,
  wall_s REAL, input_tokens INTEGER, output_tokens INTEGER,
  cached_tokens INTEGER, tool_cost_usd REAL, trace_uri TEXT,
  snapshot_uri TEXT, error TEXT, PRIMARY KEY (run_id, attempt));
CREATE TABLE IF NOT EXISTS eval_score (
  run_id TEXT, scorer TEXT, scorer_version INTEGER, value REAL,
  passed INTEGER, is_gate INTEGER, detail TEXT,
  PRIMARY KEY (run_id, scorer, scorer_version));
CREATE INDEX IF NOT EXISTS ix_run_batch ON eval_run(batch_id, task_id);
"""

class ResultStore:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()

    def put_task(self, task: EvalTask, body: dict) -> None:
        with self.lock, self.db:
            self.db.execute("INSERT OR IGNORE INTO eval_task VALUES (?,?)",
                            (task.task_id, json.dumps(body, default=str)))

    def put_run(self, r: RunRecord) -> None:
        cols = list(r.__dataclass_fields__)
        with self.lock, self.db:
            self.db.execute(
                f"INSERT OR REPLACE INTO eval_run ({','.join(cols)}) "
                f"VALUES ({','.join('?' * len(cols))})",
                [getattr(r, c) for c in cols])

    def put_score(self, run_id: str, s: Score) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO eval_score VALUES (?,?,?,?,?,?,?)",
                (run_id, s.scorer, s.version, s.value,
                 None if s.passed is None else int(s.passed),
                 int(s.is_gate), json.dumps(s.detail, default=str)))

    def finished_run_ids(self, batch_id: str) -> set[str]:
        rows = self.db.execute(
            "SELECT DISTINCT run_id FROM eval_run WHERE batch_id=? "
            "AND status != 'infra_error'", (batch_id,))
        return {r[0] for r in rows}

    def final_runs(self, batch_id: str) -> list[dict]:
        # One row per run: the highest attempt.
        q = """SELECT r.* FROM eval_run r
               JOIN (SELECT run_id, MAX(attempt) a FROM eval_run
                     WHERE batch_id=? GROUP BY run_id) m
                 ON m.run_id=r.run_id AND m.a=r.attempt"""
        cur = self.db.execute(q, (batch_id,))
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur]

    def scores_for(self, run_ids: list[str], versions: dict[str, int]
                   ) -> dict[str, list[Score]]:
        out: dict[str, list[Score]] = {rid: [] for rid in run_ids}
        if not run_ids:
            return out
        marks = ",".join("?" * len(run_ids))
        for rid, name, ver, val, passed, gate, detail in self.db.execute(
                f"SELECT * FROM eval_score WHERE run_id IN ({marks})", run_ids):
            if versions.get(name, ver) != ver:
                continue                    # a different scorer version
            out[rid].append(Score(name, ver, val,
                                  None if passed is None else bool(passed),
                                  bool(gate), json.loads(detail)))
        return out
