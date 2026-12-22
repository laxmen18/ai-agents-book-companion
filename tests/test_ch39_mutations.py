"""Does the failure-injection suite catch what it claims to?

Each test below breaks the durable kernel in one specific way, runs the
crash suite of section 39.8 against the broken kernel, and asserts that the
suite reports a violation. The table in section 39.8 is this file's output.
A crash suite that passes on a broken implementation is the failure mode
of crash suites, so this is the test of the test.
"""
import unittest
from unittest import mock

from tests import _path  # noqa: F401
import model
import durable
import store as store_module
from durable import (BLOBS, DurableKernel, EffectRecord, RunStatus, call_fingerprint,
                     idempotency_key, maybe_snapshot, step_and_emit, new_effects)
from model import ToolCall
from store import SqliteStateStore
from crashtest import (RUN_ID, count_boundaries, effect_multiset, no_effect_recorded_twice,
                       run_to_completion, run_with_crashes)
from tests.test_ch39 import refund_task


def violations(task, *, pairs: bool = False, expect=None) -> list[str]:
    """Run the suite; describe everything it catches, worst kind first."""
    crossed = count_boundaries(task, SqliteStateStore)
    clean = run_to_completion(task, SqliteStateStore())
    want = expect or dict(effect_multiset(clean))
    plans = [[n] for n in range(len(crossed))]
    if pairs:
        plans += [[n, m] for n in range(len(crossed)) for m in range(8)]
    found: list[tuple[int, str]] = []
    for plan in plans:
        where = f"crash at {crossed[plan[0]]}" + (f" then at boundary {plan[1]}" if plan[1:] else "")
        st = SqliteStateStore()
        try:
            done = run_with_crashes(task, st, plan)
        except Exception as exc:
            found.append((1, f"{where}: resume raised {type(exc).__name__}"))
            continue
        got = dict(effect_multiset(done))
        twice = [t for t, n in got.items() if n > want.get(t, 0)]
        if twice:
            found.append((0, f"{where}: far side saw {twice} more than once"))
        elif done.status is not RunStatus.COMPLETED:
            found.append((2, f"{where}: run ended {done.status.value}"))
        elif not no_effect_recorded_twice(st, RUN_ID):
            found.append((3, f"{where}: ledger has an effect twice"))
        elif any(r.status not in ("ok", "failed") for r in done.effects):
            found.append((4, f"{where}: ledger left unsettled"))
    return [msg for _, msg in sorted(found, key=lambda f: f[0])]


def first_violation(task, **kw) -> str | None:
    v = violations(task, **kw)
    return v[0] if v else None


class TheSuiteCatches(unittest.TestCase):
    def setUp(self):
        model.clear_routes()

    def test_nothing_on_the_real_kernel(self):
        self.assertIsNone(first_violation(refund_task(), pairs=True))

    def test_effect_before_intent(self):
        """ORDER A of 39.3.1: act, then record."""
        def order_a(ctx, call, store):
            rec = EffectRecord(run_id=ctx.state.run_id, step=ctx.state.step, tool=call.name,
                               fingerprint=call_fingerprint(call),
                               idempotency_key=idempotency_key(ctx.state.run_id, call),
                               effect_class=ctx.tools.effect_class(call.name),
                               status="intent", at=0.0)
            observation = ctx.tools.execute(call, ctx.capability,
                                            idempotency_key=rec.idempotency_key)
            ctx.state.effects.append(rec)
            store.checkpoint(ctx.state, ctx.lease)
            rec.status, rec.result_sha256 = "ok", durable.BLOBS.put(observation)
            store.checkpoint(ctx.state, ctx.lease)
            return observation
        with mock.patch.object(durable, "effectful_step", order_a):
            v = first_violation(refund_task())
        self.assertIsNotNone(v)
        self.assertIn("send_email", v)

    def test_key_recomputed_on_resume(self):
        """The retry derives a key instead of reading the stored one, and the
        derivation is not stable (a regenerated call id)."""
        real = DurableKernel._retry

        def recompute(self, ctx, call, rec):
            rec.idempotency_key = idempotency_key(ctx.state.run_id,
                                                  ToolCall("regenerated", call.name, call.arguments))
            return real(self, ctx, call, rec)
        with mock.patch.object(DurableKernel, "_retry", recompute):
            v = first_violation(refund_task())
        self.assertIsNotNone(v)
        self.assertIn("add_note", v)

    def test_snapshot_written_before_the_commit(self):
        def advance(self, ctx):
            rs = ctx.state
            event = self._next_event(ctx)
            new_state, emitted = step_and_emit(rs, event, ctx)
            self.store.put_snapshot(new_state)              # <- outside, and first
            with self.store.transaction() as tx:
                tx.append_events(rs.run_id, emitted)
                tx.update_run_row(new_state, expected_seq=rs.seq, lease=ctx.lease)
                for rec in new_effects(rs, new_state):
                    tx.upsert_effect(rec)
            ctx.state = new_state
            return ctx
        with mock.patch.object(DurableKernel, "advance", advance):
            v = first_violation(refund_task())
        # The snapshot is ahead of the log, so the resumed state claims a
        # sequence number the row never reached, and no worker can advance it.
        self.assertIn("resume raised ConcurrentModification", v)

    def test_guessing_what_nothing_can_decide(self):
        """reconcile_effects' last branch replaced by 'assume it failed'."""
        real = durable.reconcile_effects

        def guess(ctx, store):
            for rec in ctx.state.effects:
                if (rec.status == "intent" and not ctx.tools.has_verify(rec.tool)
                        and not ctx.tools.is_idempotent(rec.tool)):
                    rec.status = "failed"
            return real(ctx, store)
        task = refund_task(purge=True)
        with mock.patch.object(durable, "reconcile_effects", guess):
            v = first_violation(task, expect={"create_refund": 1, "send_email": 1,
                                              "add_note": 1, "purge_cache": 1})
        self.assertIsNotNone(v)
        self.assertIn("purge_cache", v)

    def test_an_upsert_that_only_promotes_intents(self):
        """The conflict clause as first written: WHERE status = 'intent'. A
        retried effect then stays 'failed' or 'unknown' in the ledger after it
        succeeds, and the next crash repeats it."""
        def narrow(self, rec):
            sql = ("INSERT INTO run_effects (run_id, idempotency_key, step, tool, effect_class, "
                   "status, fingerprint, at, finished_at, result_sha256) VALUES (?,?,?,?,?,?,?,?,?,?) "
                   "ON CONFLICT (run_id, idempotency_key) DO UPDATE SET status = excluded.status, "
                   "finished_at = excluded.finished_at, result_sha256 = excluded.result_sha256 "
                   "WHERE run_effects.status = 'intent'")
            self.db.execute(sql, rec.as_row())
        with mock.patch.object(SqliteStateStore, "_upsert_effect", narrow):
            single = violations(refund_task())
            double = violations(refund_task(), pairs=True)
        # One crash shows only a ledger that disagrees with the world...
        self.assertTrue(single and all("ledger left unsettled" in v for v in single))
        # ...and it takes a second crash to turn that into a second email.
        self.assertIn("far side saw ['send_email'] more than once", double[0])


if __name__ == "__main__":
    unittest.main()
