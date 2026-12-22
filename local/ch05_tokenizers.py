#!/usr/bin/env python3
"""Section 5.1.2's table: how three current tokenizers split the strings agents
handle badly. Runs on the CPU; downloads two tokenizer files the first time.

    pip install tiktoken transformers
    python ch05_tokenizers.py
"""
from common import save

SAMPLES = [
    ("English sentence", "The invoice was paid on the third of March."),
    ("Class name", "PaymentReconciliationServiceImpl"),
    ("UUID", "a7f3d9e2-4b1c-4e8a-9f21-6c0d3b5e7a19"),
    ("SHA-1 hash", "3f786850e387550fdab836ed7e6dc881de23001b"),
    ("Number", "1234567"),
    ("Currency", "$1,234.56"),
    ("Date, ISO", "2026-12-20T21:52:00+05:30"),
    ("Hindi sentence", "चालान का भुगतान तीन मार्च को किया गया था।"),
    ("Japanese sentence", "請求書は3月3日に支払われました。"),
    ("Indented code", "        if order.status == 'shipped':\n            return refund(order, amount)"),
    ("JSON object", '{"order_id": "A48213", "amount_cents": 1250, "reason": "damaged"}'),
]


def main():
    toks = {}
    import tiktoken
    enc = tiktoken.get_encoding("o200k_base")
    toks["o200k_base (OpenAI)"] = lambda s: len(enc.encode(s))
    from transformers import AutoTokenizer
    for label, repo in [("Llama 3", "NousResearch/Meta-Llama-3-8B"), ("Qwen3", "Qwen/Qwen3-8B")]:
        t = AutoTokenizer.from_pretrained(repo)
        toks[label] = (lambda t: lambda s: len(t.encode(s, add_special_tokens=False)))(t)
    rows = []
    for name, s in SAMPLES:
        row = {"sample": name, "text": s, "characters": len(s)}
        for k, f in toks.items():
            row[k] = f(s)
        rows.append(row)
        print(name.ljust(18), len(s), *[row[k] for k in toks])
    save("ch05_tokenizers", {"tokenizers": list(toks), "rows": rows})


if __name__ == "__main__":
    main()
