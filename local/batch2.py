"""Batch 2: tool selection, schemas and routing (Chapters 20 to 22), on the PC.

    python batch2.py            # everything (about 2 to 3 hours on an RTX 3060 Laptop)
    python batch2.py --quick    # tiny sizes, to check the setup
    python batch2.py --only sizes --only recall

Uses Ollama's native /api/chat so that num_ctx is honoured (the OpenAI-compatible
endpoint silently uses the default context and truncates a large tool block), and
checks every prompt's token count against the window it asked for.
Run against a server with OLLAMA_NUM_PARALLEL=1 (run_batch2.py starts one).
"""
from __future__ import annotations
import argparse, json, math, os, random, re, statistics, time
from common import HOST as _H, generate, model_info, save, _post, have_model
import common

AGENT = "llama3.2:3b"          # the model that chooses tools
QGEN = "qwen3:1.7b"            # writes the test queries (a different model from the chooser)
EMBED = "nomic-embed-text"     # local embedder, 0.3 GB
QUICK = False
SYSTEM = "You are an operations assistant. Handle the user's request by calling exactly one of the available tools."

# ---------------------------------------------------------------- inventory
DOMAINS = [("order", "a customer's purchase"), ("invoice", "a bill sent to a customer"),
    ("customer", "a person or company that buys from us"), ("ticket", "a customer support case"),
    ("shipment", "a parcel in transit"), ("refund_request", "a customer's request for money back"),
    ("product", "an item in the catalog"), ("stock_item", "a warehouse stock record"),
    ("supplier", "a company we buy from"), ("employee", "a member of staff"),
    ("payslip", "an employee's monthly pay statement"), ("timesheet", "hours an employee worked"),
    ("meeting", "an internal meeting"), ("calendar_event", "an entry in a shared calendar"),
    ("document", "an internal engineering document"), ("contract", "a signed agreement with a partner"),
    ("lead", "a possible future customer"), ("campaign", "a marketing email campaign"),
    ("subscription", "a customer's recurring plan"), ("payment", "money received from a customer"),
    ("coupon", "a discount code"), ("review", "a customer's product review"),
    ("warehouse", "a storage site"), ("vehicle", "a delivery van"), ("route", "a planned delivery route"),
    ("incident", "a production outage record"), ("deployment", "a release of our software"),
    ("repository", "a source code repository"), ("build", "a CI build of a repository"),
    ("alert", "a monitoring alert")]
ACTIONS = [
    ("get_{d}", "Get one {d} by its id. A {d} is {g}.", {"{d}_id": "string"}, ["{d}_id"]),
    ("list_{d}s", "List {d}s, newest first, optionally filtered by status. A {d} is {g}.",
     {"status": "string", "limit": "integer"}, []),
    ("create_{d}", "Create a new {d}. A {d} is {g}.", {"title": "string", "details": "string"}, ["title"]),
    ("update_{d}", "Change one field of an existing {d}.", {"{d}_id": "string", "field": "string", "value": "string"},
     ["{d}_id", "field", "value"]),
    ("cancel_{d}", "Cancel a {d}, with a reason. A {d} is {g}.", {"{d}_id": "string", "reason": "string"}, ["{d}_id"]),
    ("search_{d}s", "Full-text search over {d}s. A {d} is {g}.", {"query": "string"}, ["query"]),
    ("export_{d}s", "Export {d}s created since a date as CSV or JSON.", {"format": "string", "since": "string"}, ["format"]),
    ("archive_{d}", "Archive a {d} so it no longer appears in lists.", {"{d}_id": "string"}, ["{d}_id"]),
    ("assign_{d}", "Assign a {d} to a person by email.", {"{d}_id": "string", "assignee_email": "string"},
     ["{d}_id", "assignee_email"]),
    ("comment_on_{d}", "Add a comment to a {d}.", {"{d}_id": "string", "text": "string"}, ["{d}_id", "text"]),
]


def tool(name, desc, props, req):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": t} for k, t in props.items()}, "required": req}}}


def inventory() -> list[dict]:
    inv = []
    for d, g in DOMAINS:
        for n, desc, props, req in ACTIONS:
            f = lambda s: s.format(d=d, g=g)
            inv.append(tool(f(n), f(desc), {f(k): v for k, v in props.items()}, [f(r) for r in req]))
    return inv                                   # 30 x 10 = 300


def name(t): return t["function"]["name"]


# ---------------------------------------------------------------- model calls
def chat(messages, tools, *, num_ctx=8192, temperature=0.0, seed=7, model=AGENT):
    body = {"model": model, "messages": messages, "tools": tools, "stream": False, "keep_alive": "30m",
            "options": {"temperature": temperature, "seed": seed, "num_ctx": num_ctx}}
    r = _post("/api/chat", body, timeout=900)
    calls = (r.get("message") or {}).get("tool_calls") or []
    if not calls:                       # small models sometimes write the call as JSON text instead
        txt = (r.get("message") or {}).get("content", "")
        m = re.search(r"\{.*\}", txt, re.S)
        try:
            j = json.loads(m.group(0)) if m else None
        except Exception:  # noqa: BLE001
            j = None
        if isinstance(j, dict) and isinstance(j.get("name"), str):
            calls = [{"function": {"name": j["name"], "arguments": j.get("parameters") or j.get("arguments") or {}}, "from_text": True}]
    out = {"calls": [{"name": c["function"]["name"], "args": c["function"].get("arguments") or {}} for c in calls],
           "content": (r.get("message") or {}).get("content", ""), "prompt_tokens": r.get("prompt_eval_count", 0),
           "prefill_s": r.get("prompt_eval_duration", 0) / 1e9}
    out["truncated"] = out["prompt_tokens"] >= num_ctx - 8
    return out


def ctx_for(tools, extra=1500):
    return int(math.ceil((sum(len(json.dumps(t)) for t in tools) / 2.6 + extra) / 1024) * 1024)


def embed(texts: list[str]) -> list[list[float]]:
    out = []
    for i in range(0, len(texts), 64):
        out += _post("/api/embed", {"model": EMBED, "input": texts[i:i + 64], "keep_alive": "30m"})["embeddings"]
    return out


def cos(a, b):
    return sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)) + 1e-12)


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"),) * 3
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return p, (c - h) / d, (c + h) / d


def fmt(k, n):
    p, lo, hi = wilson(k, n)
    return f"{p:.2f} [{lo:.2f}, {hi:.2f}]"


# ---------------------------------------------------------------- queries
def _lines(txt, n):
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S)
    out = [re.sub(r"^[\s\-\*\d\.\)\"']+|[\"']+$", "", l).strip() for l in txt.splitlines()]
    return [l for l in out if 12 <= len(l) <= 200][:n]


def queries(inv) -> dict[str, list[str]]:
    """Two test requests per tool, written by a different model from the one choosing."""
    path = common.RESULTS / "b2_queries.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for t in inv:
        f = t["function"]
        p = ("Write 2 different short requests that a user might type to an operations assistant, each of which "
             f"should be handled by this tool. Use concrete made-up ids, names or dates. Do not mention the tool name.\n"
             f"Tool: {f['name']}: {f['description']}\nReturn one request per line, nothing else.")
        r = generate(QGEN, p, 160, num_ctx=2048, think=False, options={"temperature": 0.7, "seed": 11})
        out[f["name"]] = _lines(r["response"], 2)
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def example_queries(inv) -> dict[str, list[str]]:
    """Three generated example queries per tool for the retrieval index (§22.3), by the agent model."""
    path = common.RESULTS / "b2_example_queries.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for t in inv:
        f = t["function"]
        p = (f"Write 3 short, varied things a user might ask for that this tool handles.\nTool: {f['name']}: "
             f"{f['description']}\nOne per line, no numbering.")
        r = generate(AGENT, p, 120, num_ctx=2048, options={"temperature": 0.7, "seed": 13})
        out[f["name"]] = _lines(r["response"], 3)
    path.write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out


def picked(r):
    return r["calls"][0]["name"] if r["calls"] else None


# ---------------------------------------------------------------- §20.5 / §22.1: accuracy vs inventory size
def step_sizes():
    inv = inventory(); qs = queries(inv); rnd = random.Random(1)
    order = inv[:]; rnd.shuffle(order)
    sizes = [5, 15, 40] if QUICK else [5, 15, 40, 120, 300]
    n_q = 10 if QUICK else 100
    tv = embed([f"search_document: {name(t)}: {t['function']['description']}" for t in inv])
    tvec = {name(t): v for t, v in zip(inv, tv)}
    rows = []
    for size in sizes:
        tools = order[:size]
        pool = [(q, name(t)) for t in tools for q in qs.get(name(t), [])]
        sample = [pool[i % len(pool)] for i in random.Random(size).sample(range(max(len(pool), n_q)), n_q)]
        ctx = ctx_for(tools)
        full = [chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}], tools, num_ctx=ctx)
                for q, _ in sample]
        ok = sum(picked(r) == want for r, (_, want) in zip(full, sample))
        trunc = sum(r["truncated"] for r in full)
        # retrieval to 8 (name + description embedded), only where it changes the block
        ret = None
        if size > 8:
            qv = embed([f"search_query: {q}" for q, _ in sample]); ok_r = 0; inset = 0
            for (q, want), v in zip(sample, qv):
                top = sorted(tools, key=lambda t: -cos(v, tvec[name(t)]))[:8]
                inset += want in {name(t) for t in top}
                r = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}], top, num_ctx=ctx_for(top))
                ok_r += picked(r) == want
            ret = {"correct": ok_r, "recall_at_8": inset}
        # tool-block cost: tokens and uncached prefill time, with and without the block
        base = chat([{"role": "system", "content": SYSTEM + " " + common.nonce()}, {"role": "user", "content": "hello"}], [], num_ctx=ctx)
        blk = [chat([{"role": "system", "content": SYSTEM + " " + common.nonce()}, {"role": "user", "content": "hello"}],
                    tools, num_ctx=ctx) for _ in range(3)]
        rows.append({"tools": size, "n": n_q, "correct": ok, "truncated": trunc, "num_ctx": ctx,
                     "retrieval8": ret, "block_tokens": blk[0]["prompt_tokens"] - base["prompt_tokens"],
                     "block_prefill_s": statistics.median(b["prefill_s"] for b in blk) - base["prefill_s"]})
        print(f"  {size:>3} tools: {fmt(ok, n_q)}"
              + (f"  after retrieval to 8: {fmt(ret['correct'], n_q)} (recall@8 {ret['recall_at_8']}/{n_q})" if ret else "")
              + f"  block {rows[-1]['block_tokens']} tok, +{rows[-1]['block_prefill_s']:.2f}s  truncated {trunc}", flush=True)
    save("b2_sizes", {"model": model_info(AGENT), "embedder": model_info(EMBED), "rows": rows,
                      "note": "synthetic 300-tool inventory (30 domains x 10 actions); queries by qwen3:1.7b; temperature 0"})


# ---------------------------------------------------------------- §22.2: position in a 120-tool block
def step_position():
    inv = inventory(); qs = queries(inv); rnd = random.Random(2)
    base = inv[:]; rnd.shuffle(base); base = base[:120]
    targets = [t for t in base if qs.get(name(t))]
    n = 8 if QUICK else 40
    pick = random.Random(3).sample(targets, n)
    rows = []
    for bucket in ("first 10", "middle 100", "last 10"):
        ok = 0
        for i, t in enumerate(pick):
            rest = [x for x in base if name(x) != name(t)]
            random.Random(100 + i).shuffle(rest)
            pos = {"first 10": i % 10, "middle 100": 10 + (i * 7) % 99, "last 10": 110 + i % 10}[bucket]
            tools = rest[:pos] + [t] + rest[pos:]
            r = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": qs[name(t)][0]}],
                     tools, num_ctx=ctx_for(tools))
            ok += picked(r) == name(t)
        rows.append({"position": bucket, "n": n, "correct": ok})
        print(f"  {bucket}: {fmt(ok, n)}", flush=True)
    save("b2_position", {"model": model_info(AGENT), "rows": rows,
                         "note": "same target tools and queries in every bucket; only the target's position moves"})


# ---------------------------------------------------------------- §22.3: what to embed, and k
def step_recall():
    inv = inventory(); qs = queries(inv); ex = example_queries(inv)
    pairs = [(q, name(t)) for t in inv for q in qs.get(name(t), [])]
    if QUICK:
        pairs = pairs[:60]
    qv = embed([f"search_query: {q}" for q, _ in pairs])
    variants = {
        "Name only": lambda t: name(t).replace("_", " "),
        "Name plus description": lambda t: f"{name(t)}: {t['function']['description']}",
        "Description only": lambda t: t["function"]["description"],
        "Three generated example queries": lambda t: " | ".join(ex.get(name(t), [])) or name(t),
        "Example queries plus description": lambda t: t["function"]["description"] + " | " + " | ".join(ex.get(name(t), [])),
    }
    rows = []; ranks_best = None
    for label, fn in variants.items():
        tv = embed([f"search_document: {fn(t)}" for t in inv]); names = [name(t) for t in inv]
        ranks = []
        for (q, want), v in zip(pairs, qv):
            sc = sorted(zip((cos(v, x) for x in tv), names), reverse=True)
            ranks.append([n for _, n in sc].index(want) + 1)
        k8 = sum(r <= 8 for r in ranks)
        rows.append({"embedded": label, "n": len(pairs), "recall_at_8": k8})
        print(f"  {label}: recall@8 {fmt(k8, len(pairs))}", flush=True)
        if label == "Example queries plus description":
            ranks_best = ranks
    ks = [{"k": k, "recall": sum(r <= k for r in ranks_best)} for k in (3, 5, 8, 15, 30)]
    for k in ks:
        print(f"  k={k['k']}: {fmt(k['recall'], len(pairs))}")
    save("b2_recall", {"embedder": model_info(EMBED), "query_writer": QGEN, "example_writer": AGENT,
                       "inventory": 300, "rows": rows, "recall_vs_k": ks, "n": len(pairs)})


# ---------------------------------------------------------------- §21.3.2: argument shapes
SHAPES = {
    "4 flat scalars": ({"date": "string", "window": "string", "street": "string", "postcode": "string"},
                       lambda a: all(isinstance(a.get(k), str) and a.get(k) for k in ("date", "window", "street", "postcode"))),
    "2 flat scalars + 1 object of 2 scalars": (
        {"date": "string", "window": "string", "address": {"type": "object", "properties": {"street": {"type": "string"}, "postcode": {"type": "string"}}, "required": ["street", "postcode"]}},
        lambda a: isinstance(a.get("date"), str) and isinstance(a.get("window"), str) and isinstance(a.get("address"), dict)
                  and all(isinstance(a["address"].get(k), str) for k in ("street", "postcode"))),
    "1 object of 4 scalars": (
        {"delivery": {"type": "object", "properties": {k: {"type": "string"} for k in ("date", "window", "street", "postcode")},
                      "required": ["date", "window", "street", "postcode"]}},
        lambda a: isinstance(a.get("delivery"), dict) and all(isinstance(a["delivery"].get(k), str) for k in ("date", "window", "street", "postcode"))),
    "2 levels of nesting": (
        {"delivery": {"type": "object", "properties": {"slot": {"type": "object", "properties": {"date": {"type": "string"}, "window": {"type": "string"}}, "required": ["date", "window"]},
                                                        "address": {"type": "object", "properties": {"street": {"type": "string"}, "postcode": {"type": "string"}}, "required": ["street", "postcode"]}},
                      "required": ["slot", "address"]}},
        lambda a: isinstance(a.get("delivery"), dict) and isinstance(a["delivery"].get("slot"), dict) and isinstance(a["delivery"].get("address"), dict)
                  and all(isinstance(a["delivery"]["slot"].get(k), str) for k in ("date", "window"))
                  and all(isinstance(a["delivery"]["address"].get(k), str) for k in ("street", "postcode"))),
}


def _args(a):
    return json.loads(a) if isinstance(a, str) else (a or {})


def step_shapes():
    n = 10 if QUICK else 80
    rnd = random.Random(4); reqs = []
    for i in range(n):
        reqs.append(f"Book a delivery for {rnd.choice(['Monday', 'next Tuesday', '14 March', 'the 3rd'])} "
                    f"between {rnd.choice(['9 and 12', '1 and 5 pm', '8 and 10 in the morning'])} to "
                    f"{rnd.randint(2, 180)} {rnd.choice(['Mill Lane', 'High Street', 'Station Road', 'Park Avenue'])}, "
                    f"postcode {rnd.choice(['AB1 2CD', '560001', '641002', 'N7 8QH'])}.")
    others = inventory()[:2]
    rows = []
    for label, (props, check) in SHAPES.items():
        params = {"type": "object", "properties": {k: (v if isinstance(v, dict) else {"type": v}) for k, v in props.items()},
                  "required": list(props)}
        t = {"type": "function", "function": {"name": "schedule_delivery", "description": "Book a delivery slot to an address.", "parameters": params}}
        ok = 0
        for q in reqs:
            r = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}], [t] + others, num_ctx=4096)
            ok += bool(r["calls"]) and r["calls"][0]["name"] == "schedule_delivery" and check(_args(r["calls"][0]["args"]))
        rows.append({"shape": label, "n": n, "valid": ok})
        print(f"  {label}: {fmt(ok, n)}", flush=True)
    save("b2_shapes", {"model": model_info(AGENT), "rows": rows, "note": "same request set for every shape; valid = right tool and every required field present with the right type"})


# ---------------------------------------------------------------- §21.4.3: error format and recovery
FILES = {"api/orders.py": "def create_order(req):\n    addr = req.customer.billing_address\n    return tax_for(addr.country)  # raises when addr is None -> 500\n",
         "api/errors.py": "def handle(e):\n    return 500\n", "tests/test_orders.py": "def test_create():\n    ...\n"}
ERRORS = {
    "Exception leaked": "FileNotFoundError: [Errno 2] No such file or directory: 'api/oders.py'",
    "HTTP status": "404 Not Found",
    "Prose apology": "Sorry, I couldn't find that file.",
    "Cause named": "no file at 'api/oders.py'",
    "Cause plus next action": "no file at 'api/oders.py'. Did you mean 'api/orders.py'? Call list_dir(path='api') to see the files that exist.",
}
FT = [tool("read_file", "Read a file from the repository by path.", {"path": "string"}, ["path"]),
      tool("list_dir", "List the files in a directory of the repository.", {"path": "string"}, ["path"])]


def step_errors():
    runs = 4 if QUICK else 30
    task = "Find out why POST /orders returns 500 when the customer has no billing address. Start by reading api/oders.py."
    rows = []; samples = []
    for label, err in ERRORS.items():
        ok = 0
        for s in range(runs):
            msgs = [{"role": "system", "content": "You are a coding assistant. Use the tools to inspect the repository."},
                    {"role": "user", "content": task},
                    {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "read_file", "arguments": {"path": "api/oders.py"}}}]},
                    {"role": "tool", "content": err}]
            got = False
            for _ in range(3):
                r = chat(msgs, FT, num_ctx=4096, temperature=0.7, seed=1000 + s)
                if not r["calls"]:
                    if s < 3:
                        samples.append({"format": label, "run": s, "call": None, "content": r["content"][:300]})
                    break
                c = r["calls"][0]; a = _args(c["args"])
                if s < 3:
                    samples.append({"format": label, "run": s, "call": c, "content": r["content"][:200]})
                if c["name"] == "read_file" and str(a.get("path", "")).lstrip("./") == "api/orders.py":
                    got = True; break
                res = ("\n".join(p for p in FILES if p.startswith(a.get("path", "").rstrip("/") + "/")) or "empty"
                       if c["name"] == "list_dir" else FILES.get(a.get("path", ""), err))
                msgs += [{"role": "assistant", "content": "", "tool_calls": [{"function": {"name": c["name"], "arguments": a}}]},
                         {"role": "tool", "content": res}]
            ok += got
        rows.append({"format": label, "n": runs, "recovered": ok})
        print(f"  {label}: {fmt(ok, runs)}", flush=True)
    save("b2_errors", {"model": model_info(AGENT), "rows": rows, "samples": samples,
                       "note": "recovered = read the right file within three further steps; temperature 0.7, one seed per run"})


# ---------------------------------------------------------------- §21.2.3 rewrites and §22.6 confusion matrix
def _acc(tools, cases, system=SYSTEM, check=None):
    ok = 0
    for q, want, exp in cases:
        r = chat([{"role": "system", "content": system}, {"role": "user", "content": q}], tools, num_ctx=ctx_for(tools))
        good = picked(r) == want
        if good and check:
            good = check(_args(r["calls"][0]["args"]), exp)
        ok += good
    return ok


def step_rewrites():
    inv = inventory(); bg = random.Random(6).sample(inv, 36)
    n = 6 if QUICK else 40
    R = random.Random(7)
    help_q = ["How do I reset my password?", "Where can customers read about the returns policy?", "Is there an article on changing a delivery address?",
              "Find the help page about cancelling a subscription.", "What does our help center say about late refunds?"]
    eng_q = ["Find the design doc for the payments service.", "Where is the runbook for the database failover?", "Search the architecture notes for the cache layer.",
             "Find the engineering RFC about rate limiting.", "Look up the onboarding doc for new backend engineers."]
    cases1 = [(R.choice(help_q), "search_kb", None) if i % 2 else (R.choice(eng_q), "search_docs", None) for i in range(n)]
    sk_before = tool("search_kb", "Search articles.", {"query": "string"}, ["query"])
    sk_after = tool("search_kb", "Search customer-facing help-center articles. Not for internal engineering documents: use search_docs for those.", {"query": "string"}, ["query"])
    sd = tool("search_docs", "Search internal engineering documents.", {"query": "string"}, ["query"])
    rows = []
    def row(label, before_tools, after_tools, cases, check=None, sys_before=SYSTEM, sys_after=SYSTEM):
        b = _acc(before_tools, cases, sys_before, check); a = _acc(after_tools, cases, sys_after, check)
        rows.append({"change": label, "n": len(cases), "before": b, "after": a})
        print(f"  {label}: {fmt(b, len(cases))} -> {fmt(a, len(cases))}", flush=True)
    row("Added one negative clause naming the neighboring tool", bg + [sk_before, sd], bg + [sk_after, sd], cases1)
    # 2: return shape
    rk_q = ["Which documents mention the refund limit, and how strongly?", "Rank our docs about webhooks by relevance.",
            "Give me the best-matching document ids for 'SLA credits' with their scores.", "Which docs are most relevant to 'invoice disputes'?"]
    fd_q = ["Show me the full text of document D-1042.", "Open document D-77 and print it.", "I need the contents of doc D-5521."]
    cases2 = [(R.choice(rk_q), "find_documents", None) if i % 2 else (R.choice(fd_q), "fetch_document", None) for i in range(n)]
    fdoc = tool("fetch_document", "Get one document by id.", {"doc_id": "string"}, ["doc_id"])
    row("Named the return shape (\"returns doc_id and score\")",
        bg + [tool("find_documents", "Find documents.", {"query": "string"}, ["query"]), fdoc],
        bg + [tool("find_documents", "Find documents matching a query. Returns doc_id and score for each match, best first.", {"query": "string"}, ["query"]), fdoc], cases2)
    # 3: worked example
    cur = [("How much is 50 euros in yen?", ("EUR", "JPY")), ("Convert 120 dollars to rupees.", ("USD", "INR")),
           ("What are 75 pounds in euros?", ("GBP", "EUR")), ("200 Swiss francs in US dollars please.", ("CHF", "USD")),
           ("Convert 3000 yen to pounds.", ("JPY", "GBP"))]
    cases3 = [(q, "convert_currency", e) for q, e in (cur * (n // len(cur) + 1))[:n]]
    chk3 = lambda a, e: (str(a.get("from_currency", "")), str(a.get("to_currency", ""))) == e
    props = {"amount": "number", "from_currency": "string", "to_currency": "string"}
    row("Added one worked example call",
        bg + [tool("convert_currency", "Convert an amount between currencies.", props, list(props))],
        bg + [tool("convert_currency", "Convert an amount between currencies. Example: convert_currency(amount=50, from_currency=\"EUR\", to_currency=\"JPY\") for fifty euros in yen.", props, list(props))],
        cases3, chk3)
    # 4: units in the name
    rf = [(f"Refund {c / 100:.2f} dollars on order A{R.randint(10000, 99999)}, the item arrived broken.", c) for c in (R.randint(150, 9000) for _ in range(n))]
    cases4 = [(q, "refund_order", c) for q, c in rf]
    row("Units moved into the parameter name (amount_cents)",
        bg + [tool("refund_order", "Refund part of an order. The amount is in cents.", {"order_id": "string", "amount": "integer"}, ["order_id", "amount"])],
        bg + [tool("refund_order", "Refund part of an order.", {"order_id": "string", "amount_cents": "integer"}, ["order_id", "amount_cents"])],
        cases4, lambda a, c: int(float(a.get("amount_cents", a.get("amount", -1)) or -1)) == c)
    # 5: longer prose, no new facts
    mq = ["Set up a 30 minute call with Priya tomorrow at 3.", "Book a meeting with the design team on Friday morning.",
          "Schedule a 1:1 with Arun next Monday at 10am.", "Put a sync with finance on the 14th at noon."]
    eq = ["Add the office holiday on 25 December to the shared calendar.", "Put the quarterly town hall on the company calendar.",
          "Mark the release freeze week on the team calendar."]
    cases5 = [(R.choice(mq), "schedule_meeting", None) if i % 2 else (R.choice(eq), "create_calendar_event", None) for i in range(n)]
    cal = [t for t in inv if name(t) == "create_calendar_event"]
    short = tool("schedule_meeting", "Schedule a meeting with people at a time.", {"attendees": "string", "start": "string"}, ["attendees", "start"])
    long = tool("schedule_meeting", "Schedule a meeting.\nIt invites the people you name.\nIt takes a start time.\n"
                "Use it to set up a meeting.\nThe meeting is with people.\nIt happens at the time you give.", {"attendees": "string", "start": "string"}, ["attendees", "start"])
    bg5 = [t for t in bg if name(t) != "create_calendar_event"]
    row("Expanded from 1 line to 6 lines of prose, no new facts", bg5 + cal + [short], bg5 + cal + [long], cases5)
    # 6: policy moved to the system prompt
    esc = ["The customer says they will take legal action if this is not fixed today.", "Customer reports the heater sparked and nearly caught fire.",
           "They have contacted their lawyer about the double charge."]
    rep = ["Customer asks when their parcel will arrive.", "Customer wants to change the colour of their order.", "Customer is annoyed the app logged them out."]
    cases6 = [(R.choice(esc), "escalate_ticket", None) if i % 2 else (R.choice(rep), "reply_to_ticket", None) for i in range(n)]
    policy = "Escalate only when the customer mentions legal action or a safety risk; otherwise reply."
    rt = tool("reply_to_ticket", "Reply to a support ticket.", {"text": "string"}, ["text"])
    row("Moved a cross-tool policy from the description to the system prompt",
        bg + [tool("escalate_ticket", "Escalate a support ticket to a senior agent. " + policy, {"reason": "string"}, ["reason"]), rt],
        bg + [tool("escalate_ticket", "Escalate a support ticket to a senior agent.", {"reason": "string"}, ["reason"]), rt],
        cases6, sys_after=SYSTEM + " " + policy)
    save("b2_rewrites", {"model": model_info(AGENT), "rows": rows, "background_tools": 36,
                         "note": "each change measured alone, same request set before and after; temperature 0"})


def step_confusion():
    four = [tool("search_docs", "Search documents.", {"query": "string"}, ["query"]),
            tool("search_kb", "Search the knowledge base.", {"query": "string"}, ["query"]),
            tool("find_article", "Find an article.", {"query": "string"}, ["query"]),
            tool("lookup_policy", "Look up a company policy, such as refunds, travel or expenses.", {"query": "string"}, ["query"])]
    intents = {"search_docs": ["Find the design doc for the billing service.", "Search the engineering docs for the deploy checklist.",
                               "Where's the architecture write-up for search?", "Find internal docs about the cache."],
               "search_kb": ["Search the help center for password reset steps.", "What does the knowledge base say about shipping times?",
                             "Find the KB entry on account deletion.", "Search support answers about late deliveries."],
               "find_article": ["Find the blog article we published on sustainability.", "Get me the press article about our funding round.",
                                "Find the newsletter article from March.", "Find the article about our new warehouse."],
               "lookup_policy": ["What's the travel expense limit for hotels?", "Look up the refund policy for opened items.",
                                 "What is the policy on working from abroad?", "Check the expenses policy for team dinners."]}
    bg = random.Random(8).sample(inventory(), 36)
    names4 = [name(t) for t in four]; mat = {}
    for want, qs in intents.items():
        cnt = {k: 0 for k in names4 + ["other"]}
        cases = (qs * 10)[:6 if QUICK else 30]
        for i, q in enumerate(cases):
            r = chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}], bg + four,
                     num_ctx=ctx_for(bg + four), temperature=0.7, seed=500 + i)
            p = picked(r); cnt[p if p in names4 else "other"] += 1
        mat[want] = {k: v / len(cases) for k, v in cnt.items()}
        print(f"  {want:<14}" + "  ".join(f"{mat[want][k]:.2f}" for k in names4 + ["other"]), flush=True)
    save("b2_confusion", {"model": model_info(AGENT), "matrix": mat, "runs_per_row": 6 if QUICK else 30,
                          "note": "four vaguely described neighbours among 36 background tools; temperature 0.7"})


STEPS = {"sizes": step_sizes, "position": step_position, "recall": step_recall, "shapes": step_shapes,
         "errors": step_errors, "rewrites": step_rewrites, "confusion": step_confusion}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=list(STEPS), action="append")
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args(); QUICK = a.quick
    for m in (AGENT, QGEN, EMBED):
        if not have_model(m):
            print(f"pulling {m}", flush=True)
            _post("/api/pull", {"model": m, "stream": False}, timeout=3600)
    t0 = time.time()
    for k in a.only or list(STEPS):
        print(f"== {k}", flush=True)
        try:
            STEPS[k]()
        except Exception as e:  # noqa: BLE001
            print(f"  {k} failed: {e!r}", flush=True)
            save(f"b2_{k}_error", {"error": repr(e)})
    print(f"batch 2 done in {(time.time() - t0) / 60:.0f} min")
