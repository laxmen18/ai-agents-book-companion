"""support_desk.py: a far side with effects, for Chapter 39's tests.

Five tools over one fake world, chosen to cover every branch of
reconcile_effects (39.4):

    lookup_order   read
    create_refund  destructive, idempotent with a key, and verifiable
    add_note       write, idempotent with a key
    send_email     destructive, NOT idempotent, verifiable (24.2.1's companion)
    purge_cache    destructive, neither: the branch only a person can settle

The world records every effect it actually applied, with the reference the
caller sent, which is what makes "did this happen" answerable afterwards.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from tools import Tool, ToolRegistry
from durable import Effect, Outcome, ToolPlane, SimplePolicy, Gateway, Deps, Config, RunState
import fakes


@dataclass
class World:
    orders: dict = field(default_factory=lambda: {
        "ord_1001": {"customer": "dana@example.com", "total_cents": 4200, "status": "delivered"}})
    refunds: dict = field(default_factory=dict)      # key -> refund (deduplicated)
    notes: dict = field(default_factory=dict)        # key -> note (deduplicated)
    emails: list = field(default_factory=list)       # NOT deduplicated
    purges: list = field(default_factory=list)       # NOT deduplicated
    applied: list = field(default_factory=list)      # (tool, reference), in order

    def find(self, tool: str, reference: str) -> bool:
        return (tool, reference) in self.applied


def make_tools(world: World, *, purge_declared_safe: bool = False) -> ToolPlane:
    def lookup_order(order_id: str) -> str:
        return json.dumps(world.orders[order_id])

    def create_refund(order_id: str, amount_cents: int, idempotency_key: str = "") -> str:
        if idempotency_key not in world.refunds:
            world.refunds[idempotency_key] = {"order": order_id, "amount_cents": amount_cents}
            world.applied.append(("create_refund", idempotency_key))
        return f"refund created for {order_id}: {amount_cents} cents"

    def add_note(order_id: str, text: str, idempotency_key: str = "") -> str:
        if idempotency_key not in world.notes:
            world.notes[idempotency_key] = (order_id, text)
            world.applied.append(("add_note", idempotency_key))
        return f"note added to {order_id}"

    def send_email(to: str, subject: str, idempotency_key: str = "") -> str:
        world.emails.append({"to": to, "subject": subject, "ref": idempotency_key})
        world.applied.append(("send_email", idempotency_key))
        return f"email sent to {to}"

    def purge_cache(scope: str, idempotency_key: str = "") -> str:
        world.purges.append(scope)
        world.applied.append(("purge_cache", idempotency_key))
        return f"cache purged: {scope}"

    obj = lambda **props: {"type": "object", "properties": props, "required": list(props),
                           "additionalProperties": False}
    s, i = {"type": "string"}, {"type": "integer"}
    registry = ToolRegistry([
        Tool("lookup_order", "Read an order.", obj(order_id=s), lookup_order),
        Tool("create_refund", "Refund an order.", obj(order_id=s, amount_cents=i), create_refund),
        Tool("add_note", "Add an internal note to an order.", obj(order_id=s, text=s), add_note),
        Tool("send_email", "Email the customer.", obj(to=s, subject=s), send_email),
        Tool("purge_cache", "Purge a cache scope.", obj(scope=s), purge_cache),
    ])
    by_ref = lambda tool: (lambda rec: Outcome(
        world.find(tool, rec.idempotency_key),
        {"send_email": "email sent to dana@example.com",
         "create_refund": "refund created for ord_1001: 4200 cents"}.get(tool, "")))
    verifiers = {"create_refund": by_ref("create_refund"), "send_email": by_ref("send_email")}
    if purge_declared_safe:
        verifiers["purge_cache"] = by_ref("purge_cache")
    return ToolPlane(
        registry,
        effects={"lookup_order": Effect(Effect.READ),
                 "create_refund": Effect(Effect.DESTRUCTIVE, idempotent_with_key=True),
                 "add_note": Effect(Effect.WRITE, idempotent_with_key=True),
                 "send_email": Effect(Effect.DESTRUCTIVE),
                 "purge_cache": Effect(Effect.DESTRUCTIVE)},
        verifiers=verifiers)


def _reply(step: int, calls=(), content=None) -> dict:
    """A response whose tool-call ids depend only on the step, so a model
    call repeated after a crash asks for the same calls under the same ids."""
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = [{"id": f"call_{step}_{i}", "type": "function",
                              "function": {"name": n, "arguments": json.dumps(a)}}
                             for i, (n, a) in enumerate(calls)]
    return {"choices": [{"message": msg, "finish_reason": "tool_calls" if calls else "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 20}}


def refund_agent(messages: list[dict], *, purge: bool = False) -> dict:
    """Look up, refund, then email and note in one batch, then answer."""
    n = len([m for m in messages if m["role"] == "assistant"])
    if n == 0:
        return _reply(1, [("lookup_order", {"order_id": "ord_1001"})])
    if n == 1:
        return _reply(2, [("create_refund", {"order_id": "ord_1001", "amount_cents": 4200})])
    if n == 2:
        batch = [("send_email", {"to": "dana@example.com", "subject": "Your refund"}),
                 ("add_note", {"order_id": "ord_1001", "text": "refunded in full"})]
        if purge:
            batch.append(("purge_cache", {"scope": "orders/ord_1001"}))
        return _reply(3, batch)
    return _reply(4, content="Refunded ord_1001 in full and emailed the customer.")


GOAL = "Refund order ord_1001 in full and tell the customer."
