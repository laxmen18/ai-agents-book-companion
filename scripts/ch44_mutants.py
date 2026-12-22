#!/usr/bin/env python3
"""Section 44.5.1: what the property test catches.

    python3 scripts/ch44_mutants.py [--runs 400] [--seed 0]

Ten defects are put into the runtime, one at a time. Five are the mutants
of section 39.8, which Chapter 39's crash suite was built to catch. Five
are defects this repository really had, or would have had: four that the
work on Chapters 43 and 44 found and fixed, and the absence of the schema
check of section 44.3. For each, the eight properties of fixtures/sim.py
are run over generated sequences until one fails, and the table says how
many sequences that took and how short the counter-example shrank.

"not found" is a result. It means these properties, over this many
sequences of this generator, do not see that defect; another kind of test
has to.
"""
import argparse
import contextlib
import pathlib
import sys
import time
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures")]
sys.modules.pop("trace", None)

import durable                                              # noqa: E402
import model                                                # noqa: E402
import proptest                                             # noqa: E402
import reliability                                          # noqa: E402
import store as store_module                                # noqa: E402
from agent import tool_error                                # noqa: E402
from durable import (DurableKernel, EffectRecord, RunStatus, ToolPlane, call_fingerprint,
                     idempotency_key, new_effects, step_and_emit)                 # noqa: E402
from machine import S, TERMINAL                             # noqa: E402
from model import ToolCall                                  # noqa: E402
from reliability import GuardedPlane                        # noqa: E402
from sim import Sim                                         # noqa: E402
from tools import Transient                                 # noqa: E402


# --- the five of section 39.8 -------------------------------------------------------------
def effect_before_intent():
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
    return mock.patch.object(durable, "effectful_step", order_a)


def key_recomputed_on_resume():
    real = DurableKernel._retry

    def recompute(self, ctx, call, rec):
        rec.idempotency_key = idempotency_key(
            ctx.state.run_id, ToolCall("regenerated", call.name, call.arguments))
        return real(self, ctx, call, rec)
    return mock.patch.object(DurableKernel, "_retry", recompute)


def snapshot_before_commit():
    def advance(self, ctx):
        rs = ctx.state
        event = self._next_event(ctx)
        new_state, emitted = step_and_emit(rs, event, ctx)
        self.store.put_snapshot(new_state)              # outside the transaction, and first
        with self.store.transaction() as tx:
            tx.append_events(rs.run_id, emitted)
            tx.update_run_row(new_state, expected_seq=rs.seq, lease=ctx.lease)
            for rec in new_effects(rs, new_state):
                tx.upsert_effect(rec)
        ctx.state = new_state
        return ctx
    return mock.patch.object(DurableKernel, "advance", advance)


def guessing_what_nothing_can_decide():
    real = durable.reconcile_effects

    def guess(ctx, store):
        for rec in ctx.state.effects:
            if (rec.status == "intent" and not ctx.tools.has_verify(rec.tool)
                    and not ctx.tools.is_idempotent(rec.tool)):
                rec.status = "failed"
        return real(ctx, store)
    return mock.patch.object(durable, "reconcile_effects", guess)


def upsert_only_promotes_intents():
    def upsert(self, rec):
        self.db.execute(
            "INSERT INTO run_effects (run_id, idempotency_key, step, tool, effect_class, "
            " status, fingerprint, at, finished_at, result_sha256) VALUES (?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (run_id, idempotency_key) DO UPDATE SET status = excluded.status, "
            " finished_at = excluded.finished_at, result_sha256 = excluded.result_sha256 "
            "WHERE run_effects.status = 'intent'", rec.as_row())
    return mock.patch.object(store_module.SqliteStateStore, "_upsert_effect", upsert)


# --- five this repository had, or nearly had ------------------------------------------------
def finished_and_still_waiting():
    """43.6's first finding: a run parked for a person keeps its `resume`
    after it has moved on."""
    def settle(rs, at):
        if rs.machine is S.ANSWERED:
            rs.status = RunStatus.COMPLETED
        elif rs.machine in TERMINAL:
            rs.status = RunStatus.FAILED
        elif rs.machine in (S.AWAITING_APPROVAL, S.BACKING_OFF):
            if rs.status is not RunStatus.SUSPENDED:
                rs.suspended_at = at
            rs.status = RunStatus.SUSPENDED
        else:
            rs.status = RunStatus.RUNNING
            if rs.suspended_at is not None:
                rs.started_at += at - rs.suspended_at
                rs.suspended_at = None
    return mock.patch.object(durable, "_settle_status", settle)


def denied_keeps_its_approval():
    """43.6's second: section 18.2.3's step() did not clear the approval
    when it was denied."""
    real = durable.step

    def step(rs, event, ctx):
        before = rs.approval_id
        out = real(rs, event, ctx)
        if event.kind == "denied":
            rs.approval_id = before
        return out
    return mock.patch.object(durable, "step", step)


def exhausted_retries_reported_as_failure():
    """What 43.3.1's loop did before 44.5: a write whose attempts ran out
    was reported to the model as failed."""
    real = GuardedPlane._attempts

    def attempts(self, call, cap, key, breaker):
        try:
            return real(self, call, cap, key, breaker)
        except reliability.Ambiguous as unknown:
            return tool_error(f"{call.name} failed", because=str(unknown),
                              now_what="do not call it again now")
    return mock.patch.object(GuardedPlane, "_attempts", attempts)


class _Forgets(set):
    def __contains__(self, key):
        return False


class OnTheSim:
    """A defect that is put into one Sim and not into a module."""

    def __init__(self, apply):
        self.apply = apply


def error_after_no_answer_is_believed():
    """The counter-example of 44.5.1: an error in answer to a retry is
    taken as proof that the attempt before it did not happen."""
    @contextlib.contextmanager
    def patched():
        yield OnTheSim(lambda sim: setattr(sim.rel, "unsettled", _Forgets()))
    return patched()


def no_schema_check():
    """44.3: nothing between the model and the handler."""
    return mock.patch.object(ToolPlane, "invalid", lambda self, call: None)


MUTANTS = [
    ("the effect, then the intent (39.8)", effect_before_intent),
    ("idempotency key recomputed on resume (39.8)", key_recomputed_on_resume),
    ("snapshot written before the commit (39.8)", snapshot_before_commit),
    ("guessing what nothing can decide (39.8)", guessing_what_nothing_can_decide),
    ("upsert that only promotes intents (39.8)", upsert_only_promotes_intents),
    ("a finished run still waiting (43.6)", finished_and_still_waiting),
    ("a denied approval kept (43.6)", denied_keeps_its_approval),
    ("exhausted retries reported as failure", exhausted_retries_reported_as_failure),
    ("an error after no answer is believed", error_after_no_answer_is_believed),
    ("no schema check before the handler (44.3)", no_schema_check),
]


def hunt(make, runs: int, seed):
    with make() as patched:
        mutate = patched.apply if isinstance(patched, OnTheSim) else None

        def check(example):
            model.clear_routes()
            Sim(example, mutate=mutate).play()
        try:
            proptest.forall(check, runs=runs, max_len=120, seed=seed)
        except proptest.Falsified as found:
            return found
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=400)
    ap.add_argument("--seed", default="0")
    a = ap.parse_args()
    print(f"up to {a.runs} generated sequences per defect, seed {a.seed!r}\n")
    print(f"{'defect':46} {'found on':>9} {'shrunk to':>10}   what failed")
    t0 = time.time()
    clean = hunt(contextlib.nullcontext, a.runs, a.seed)
    print(f"{'(none: the runtime as it is)':46} {'never' if clean is None else clean.index + 1:>9}")
    caught = 0
    for label, make in MUTANTS:
        found = hunt(make, a.runs, a.seed)
        if found is None:
            print(f"{label:46} {'not found':>9}")
            continue
        caught += 1
        why = str(found.error).splitlines()[0][:70]
        print(f"{label:46} {found.index + 1:>9} {len(found.example):>7} choices   "
              f"{type(found.error).__name__}: {why}")
    print(f"\n{caught} of {len(MUTANTS)} found; {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
