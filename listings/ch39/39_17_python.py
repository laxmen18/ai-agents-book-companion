class PostgresStateStore:
    def __init__(self, pool):              # a psycopg ConnectionPool
        self.pool = pool

    @contextmanager
    def transaction(self):
        with self.pool.connection() as conn, conn.transaction():
            yield _Tx(conn)

class _Tx:
    def __init__(self, conn):
        self.conn = conn

    def append_events(self, run_id: str, events: list[Event]) -> None:
        self.conn.executemany(
            "INSERT INTO run_events (run_id, seq, kind, payload, at) "
            "VALUES (%s, %s, %s, %s, %s)",
            [(run_id, e.seq, e.kind, Json(e.payload), e.at) for e in events])

    def update_run_row(self, s: RunState, *, expected_seq: int, lease: Lease) -> None:
        # The WHERE clause is optimistic concurrency: if another worker
        # advanced this run, our write fails rather than clobbering it.
        n = self.conn.execute(
            "UPDATE runs SET status=%s, machine=%s, seq=%s, resume_at=%s, "
            "       resume_key=%s, updated_at=now() "
            "WHERE run_id=%s AND seq=%s AND worker_id=%s",
            (s.status, s.machine, s.seq,
             s.resume.at if s.resume else None, s.resume.key if s.resume else None,
             s.run_id, expected_seq, lease.worker_id)).rowcount
        if n != 1:
            raise ConcurrentModification(s.run_id, expected_seq=expected_seq)

    def upsert_effect(self, rec: EffectRecord) -> None:
        # ON CONFLICT DO UPDATE, not DO NOTHING: an intent being promoted to
        # an outcome is a legitimate second write under the same key.
        self.conn.execute(
            "INSERT INTO run_effects (run_id, idempotency_key, step, tool, "
            "  effect_class, status, fingerprint, at, finished_at, result_sha256) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            "ON CONFLICT (run_id, idempotency_key) DO UPDATE "
            "  SET status = EXCLUDED.status, "
            "      finished_at = EXCLUDED.finished_at, "
            "      result_sha256 = EXCLUDED.result_sha256 "
            "  WHERE run_effects.status <> 'ok'",      # never reopen a done effect
            rec.as_row())
