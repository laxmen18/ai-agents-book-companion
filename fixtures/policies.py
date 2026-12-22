"""Deterministic model 'brains' for the fixtures.

A policy sees the provider-format messages and returns a provider-format
response (fakes.response). These are not agents; they are the fixed half of
a test, so that everything else (loop, registry, trace, machine, harness) is
exercised for real.
"""
from __future__ import annotations

import json
import random
import re

from fakes import response


def _tool_results(messages: list[dict]) -> list[str]:
    return [m["content"] for m in messages if m["role"] == "tool"]


def orders_debugger(messages: list[dict], *, use_finish: bool = True) -> dict:
    """Walks the Chapter 11 investigation: endpoint, field, formatter.

    Each step reads the previous observation, so a broken tool changes what
    it does next (which is what the tool tests rely on)."""
    seen = _tool_results(messages)
    n = len([m for m in messages if m["role"] == "assistant"])
    if n == 0:
        return response(calls=[("search", {"pattern": "orders"})])
    if n == 1:
        return response(calls=[("search", {"pattern": "billing_address"})])
    if n == 2:
        m = re.search(r"(api/\w+\.py):(\d+)", seen[-1])
        path = m.group(1) if m else "api/orders.py"
        return response(calls=[("read_file", {"path": path})])
    if n == 3:
        return response(calls=[("read_file", {"path": "models/customer.py"})])
    if n == 4:
        return response(calls=[("search", {"pattern": "def format_address"})])
    if n == 5:
        m = re.search(r"([\w/]+\.py):\d+: def format_address", seen[-1])
        return response(calls=[("read_file", {"path": m.group(1) if m else "util/addr.py"})])
    source = seen[-1]
    if "addr.line1" in source and "if addr is None" not in source.split("def format_short")[0]:
        answer = ("util/addr.py:format_address reads addr.line1 without a None check, "
                  "and api/orders.py:order_view calls it with customer.billing_address, "
                  "which is None for customers without a billing address. The "
                  "AttributeError becomes a 500 in api/errors.py:to_response.")
    else:
        answer = "I could not find the cause."
    if use_finish:
        return response(calls=[("finish", {"answer": answer})])
    return response(content=answer)


def flaky(policy, p_wrong: float, seed: int):
    """Wrap a policy so that, with probability p_wrong per run, it gives up
    early with a wrong answer. Gives the harness a success rate to measure."""
    rng = random.Random(seed)
    wrong = rng.random() < p_wrong

    def wrapped(messages):
        if wrong and len([m for m in messages if m["role"] == "assistant"]) == 2:
            return response(calls=[("finish", {"answer": "The bug is in models/order.py."})])
        return policy(messages)
    return wrapped


def from_transcript(policy):
    """Adapt a history-reading policy to an assembled context (Chapter 30),
    where the model sees one user message holding a transcript, not the
    native message list. Reads the step count from the progress segment and
    the tool outputs from the transcript."""
    def wrapped(messages: list[dict]) -> dict:
        text = messages[-1]["content"] if messages else ""
        m = re.search(r"Steps taken: (\d+)\.", text)
        n = int(m.group(1)) if m else 0
        outs = re.findall(r"\n-> (.*?)(?=\n\[step |\n\n## |\ncalled |\Z)", text, re.S)
        fake = [{"role": "assistant"}] * n + [{"role": "tool", "content": o} for o in outs]
        return policy(fake)
    return wrapped
