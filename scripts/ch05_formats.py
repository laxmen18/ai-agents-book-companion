#!/usr/bin/env python3
"""Section 5.1.2: the same five records, rendered five ways, counted.

    pip install mistral-common==1.12.0      # the only script here with a dependency
    python3 scripts/ch05_formats.py

The count needs a real tokenizer, and the standard library has none. This one
is Tekken, the byte-pair tokenizer shipped inside the `mistral-common` package
(no download at run time). Another tokenizer gives other counts and, in my
experience, the same order.
"""
import csv
import io
import json

RECORDS = [
    ("tkt_4410", "9f1c2a6e-5b7d-4e3a-8c41-2d6f0a9b7e15", "2026-03-14", "Dana Whitfield",
     "Double charge on my order", "open", 49.00),
    ("tkt_4411", "3b8e7d10-c2a4-4f6b-9e57-81a0d4c3f2b6", "2026-03-14", "Luis Ortega",
     "Refund has not arrived", "pending", 120.50),
    ("tkt_4415", "d47a0c93-1e6f-4b28-a5d9-6c3e8f1b0a72", "2026-03-15", "Mei Tanaka",
     "Cannot change delivery address", "open", 0.00),
    ("tkt_4419", "62c5f8ab-9d03-4a71-b6e2-f0a13d7c4e98", "2026-03-15", "Sam Okafor",
     "Charged after cancelling", "escalated", 18.99),
    ("tkt_4423", "a80b3e5d-7f29-4c16-8d4a-15e9c6b2f037", "2026-03-16", "Priya Raman",
     "Invoice shows the wrong tax rate", "closed", 310.00),
]
FIELDS = ("id", "opened", "customer", "subject", "status", "amount")


def rows(full_ids: bool = False):
    for short, uuid, opened, customer, subject, status, amount in RECORDS:
        yield dict(zip(FIELDS, (uuid if full_ids else short, opened, customer, subject,
                                status, amount)))


def prose() -> str:
    return " ".join(f"Ticket {r['id']} was opened on {r['opened']} by {r['customer']} about "
                    f"\"{r['subject']}\"; it is {r['status']} and concerns ${r['amount']:.2f}."
                    for r in rows())


def as_csv() -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(FIELDS)
    for r in rows():
        writer.writerow([r[f] if f != "amount" else f"{r[f]:.2f}" for f in FIELDS])
    return out.getvalue()


def markdown() -> str:
    lines = ["| " + " | ".join(FIELDS) + " |", "|" + "---|" * len(FIELDS)]
    lines += ["| " + " | ".join(str(r[f]) if f != "amount" else f"{r[f]:.2f}" for f in FIELDS)
              + " |" for r in rows()]
    return "\n".join(lines) + "\n"


def compact_json() -> str:
    return json.dumps(list(rows()), separators=(",", ":"))


def pretty_json(full_ids: bool = False) -> str:
    return json.dumps(list(rows(full_ids)), indent=2)


RENDERINGS = [
    ("CSV with a header", as_csv),
    ("Markdown table", markdown),
    ("Prose sentences", prose),
    ("JSON, compact", compact_json),
    ("JSON, pretty-printed", pretty_json),
    ("JSON, pretty-printed, full UUIDs", lambda: pretty_json(full_ids=True)),
]


def counter():
    try:
        from mistral_common.tokens.tokenizers.mistral import MistralTokenizer
    except ImportError:
        raise SystemExit("this script needs a tokenizer: pip install mistral-common==1.12.0")
    tok = MistralTokenizer.v3(is_tekken=True).instruct_tokenizer.tokenizer
    return lambda text: len(tok.encode(text, bos=False, eos=False))


def table() -> list[tuple[str, int, int, float]]:
    count = counter()
    measured = [(name, len(render()), count(render())) for name, render in RENDERINGS]
    base = measured[0][2]
    return [(name, chars, tokens, tokens / base) for name, chars, tokens in measured]


def main() -> None:
    print(f"{'format':<34} {'chars':>6} {'tokens':>7} {'relative':>9}")
    for name, chars, tokens, rel in table():
        print(f"{name:<34} {chars:>6} {tokens:>7} {rel:>8.1f}x")


if __name__ == "__main__":
    main()
