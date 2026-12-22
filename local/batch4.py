"""Batch 4: reasoning, confidence, structured output and delegation (Chapters 9, 36, 58, 59, 60), on the PC.

    python batch4.py [--quick] [--only pal|confidence|json|telephone|briefs]

Model-generated Python (the program-aided rows) runs in a separate interpreter with -I,
a 5-second timeout, in an empty temporary folder, and only if it imports nothing but
math, datetime and fractions and touches no files, network or processes.
"""
from __future__ import annotations
import argparse, json, math, os, random, re, statistics, subprocess, sys, tempfile, time
from datetime import date, timedelta
import common
from common import generate, model_info, save, _post, have_model

AGENT = "llama3.2:3b"; SMALL = "llama3.2:1b"; OTHER = "qwen3:1.7b"
QUICK = False


def gen(model, prompt, n=200, temperature=0.0, seed=7, fmt=None, ctx=4096):
    opts = {"temperature": temperature, "seed": seed}
    body_extra = {}
    if fmt is not None:
        body = {"model": model, "prompt": prompt, "stream": False, "format": fmt, "keep_alive": "30m",
                "options": {"num_predict": n, "num_ctx": ctx, **opts}}
        if model.startswith("qwen3"):
            body["think"] = False
        return _post("/api/generate", body)
    return generate(model, prompt, n, num_ctx=ctx, options=opts, think=False if model.startswith("qwen3") else None)


def wilson(k, n, z=1.96):
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return p, (c - h) / d, (c + h) / d


# ------------------------------------------------------------------ §36.4: compute in prose, or write code
SAFE = re.compile(r"\b(os|sys|subprocess|socket|shutil|pathlib|open|eval|exec|__import__|requests|urllib|input)\b")


def run_code(src):
    src = re.sub(r"^```(?:python)?|```$", "", src.strip(), flags=re.M).strip()
    for imp in re.findall(r"^\s*(?:import|from)\s+(\w+)", src, flags=re.M):
        if imp not in ("math", "datetime", "fractions"):
            return None
    if SAFE.search(src):
        return None
    with tempfile.TemporaryDirectory() as d:
        try:
            r = subprocess.run([sys.executable, "-I", "-c", src], cwd=d, capture_output=True, text=True, timeout=5,
                               env={"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")})
            return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else None
        except Exception:  # noqa: BLE001
            return None


def pal_tasks(n):
    R = random.Random(21); T = []
    for _ in range(n):                                   # multi-step arithmetic
        a, b, c, d = R.randint(120, 980), R.randint(13, 97), R.randint(1500, 9800), R.randint(3, 19)
        T.append(("Multi-step arithmetic", f"A warehouse holds {a} crates of {b} units each. It ships {c} units, then splits what is left equally across {d} stores, discarding any remainder. How many units does each store get?",
                  str((a * b - c) // d)))
    for _ in range(n):                                   # dates
        y, m, dd, k = 2026, R.randint(1, 12), R.randint(1, 28), R.randint(40, 400)
        d0 = date(y, m, dd); d1 = d0 + timedelta(days=k)
        T.append(("Date arithmetic", f"What date is {k} days after {d0.isoformat()}? Answer as YYYY-MM-DD.", d1.isoformat()))
    for _ in range(n):                                   # sorting and counting
        xs = [R.randint(10, 99) for _ in range(40)]; t = R.randint(30, 70)
        T.append(("Sorting and counting over 40 items", f"Here are 40 numbers: {', '.join(map(str, xs))}. How many of them are greater than {t}?",
                  str(sum(x > t for x in xs))))
    for _ in range(n):                                   # sets
        A = sorted(R.sample(range(1, 60), 15)); B = sorted(R.sample(range(1, 60), 15))
        T.append(("Set operations", f"Set A = {A}. Set B = {B}. How many numbers are in A or B but not in both?", str(len(set(A) ^ set(B)))))
    return T


def norm_ans(s):
    m = re.findall(r"\d{4}-\d{2}-\d{2}|-?\d+", s.replace(",", ""))
    return m[-1] if m else s.strip()


def step_pal():
    tasks = pal_tasks(5 if QUICK else 40); rows = {}; samples = []
    for kind, q, gold in tasks:
        r1 = gen(AGENT, q + "\nWork it out, then give the final answer on the last line as 'Answer: <value>'.", 400)
        a1 = norm_ans(r1["response"].split("Answer:")[-1])
        r2 = gen(AGENT, q + "\nDo not compute it yourself. Write a short Python 3 program that computes the answer and prints only the answer. Reply with the code only.", 400)
        out = run_code(r2["response"]); a2 = norm_ans(out) if out else None
        st = rows.setdefault(kind, {"n": 0, "prose": 0, "code": 0, "code_refused_or_crashed": 0})
        st["n"] += 1; st["prose"] += a1 == gold; st["code"] += a2 == gold; st["code_refused_or_crashed"] += out is None
        if st["n"] <= 6:
            samples.append({"kind": kind, "q": q, "gold": gold, "prose_tail": r1["response"][-160:], "code": r2["response"][:600], "ran": out})
    for k, v in rows.items():
        print(f"  {k}: computes {v['prose']}/{v['n']}  writes code {v['code']}/{v['n']}  (code did not run: {v['code_refused_or_crashed']})", flush=True)
    save("b4_pal", {"model": model_info(AGENT), "rows": rows, "samples": samples, "note": "temperature 0; code run sandboxed, see batch4.py"})


# ------------------------------------------------------------------ §36.5 and §58.6.1: confidence and voting
def comparison_questions(n):
    from datasets import load_dataset
    try:
        ds = load_dataset("hotpotqa/hotpot_qa", "distractor", split="validation")
    except Exception:  # noqa: BLE001
        ds = load_dataset("hotpot_qa", "distractor", split="validation", trust_remote_code=True)
    rows = [r for r in ds if r["type"] == "comparison"]
    random.Random(17).shuffle(rows)
    return [(r["question"], r["answer"]) for r in rows[:n]]


def _norm(s):
    s = s.lower(); s = re.sub(r"\b(a|an|the)\b", " ", s); s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(s.split())


def ok(pred, gold):
    p, g = _norm(pred), _norm(gold)
    return bool(g) and (p == g or f" {g} " in f" {p} ")


PROMPTS = ["Answer in a few words: {q}", "Question: {q}\nShort answer:", "{q} Reply with just the answer.",
           "You are a careful quiz expert. {q} Give only the answer.", "Q: {q}\nA (one short phrase):"]


def auroc(scores, labels):
    pos = [s for s, l in zip(scores, labels) if l]; neg = [s for s, l in zip(scores, labels) if not l]
    if not pos or not neg:
        return float("nan")
    return sum((p > q) + 0.5 * (p == q) for p in pos for q in neg) / (len(pos) * len(neg))


def maj(answers, gold):
    groups = {}
    for a in answers:
        groups.setdefault(_norm(a)[:40], []).append(a)
    best = max(groups.values(), key=len)
    return ok(best[0], gold), len(best) / len(answers)


def step_confidence():
    qs = comparison_questions(30 if QUICK else 200)
    rec = []
    for q, gold in qs:
        g = gen(AGENT, f"Answer the question in a few words, then on a new line give your confidence that the answer is right "
                       f"as a number from 0 to 100, as 'Confidence: <number>'.\nQuestion: {q}", 60)
        ans = g["response"].split("Confidence")[0].strip().splitlines()[0] if g["response"].strip() else ""
        m = re.search(r"Confidence:\s*(\d+)", g["response"]); conf = int(m.group(1)) / 100 if m else None
        same = [gen(AGENT, PROMPTS[0].format(q=q), 30, temperature=0.8, seed=100 + i)["response"] for i in range(5)]
        varied = [gen(AGENT, PROMPTS[i].format(q=q), 30, temperature=0.8, seed=200 + i)["response"] for i in range(5)]
        models = [gen(m_, PROMPTS[0].format(q=q), 30, temperature=0.0)["response"] for m_ in (AGENT, OTHER, SMALL)]
        models_v = [gen(m_, PROMPTS[i].format(q=q), 30, temperature=0.0)["response"] for i, m_ in enumerate((AGENT, OTHER, SMALL))]
        rec.append({"q": q, "gold": gold, "greedy": ans, "conf": conf, "same": same, "varied": varied, "models": models, "models_v": models_v})
    n = len(rec)
    correct = [ok(r["greedy"], r["gold"]) for r in rec]
    # calibration of verbalized confidence
    bins = {}
    for r, c in zip(rec, correct):
        if r["conf"] is None:
            continue
        b = min(9, int(r["conf"] * 10)); bins.setdefault(b, []).append(c)
    cal = [{"stated": (b + 0.5) / 10, "actual": sum(v) / len(v), "n": len(v)} for b, v in sorted(bins.items())]
    ece = sum(x["n"] * abs(x["stated"] - x["actual"]) for x in cal) / max(1, sum(x["n"] for x in cal))
    # signals
    verb = [r["conf"] if r["conf"] is not None else 0.5 for r in rec]
    agree = [maj(r["same"], r["gold"])[1] for r in rec]
    xmodel = [maj(r["models"], r["gold"])[1] for r in rec]
    signals = {"verbalized": auroc(verb, correct), "agreement_k5": auroc(agree, correct), "cross_model_agreement": auroc(xmodel, correct)}
    # voting
    def acc(key):
        return sum(maj(r[key], r["gold"])[0] for r in rec) / n
    p1 = sum(ok(r["same"][0], r["gold"]) for r in rec) / n
    single = {"single sample": p1, "greedy": sum(correct) / n}
    votes = {k: acc(k) for k in ("same", "varied", "models", "models_v")}
    # pairwise error correlation within a configuration (phi coefficient between voters' errors)
    def rho(key):
        cols = list(zip(*[[not ok(a, r["gold"]) for a in r[key]] for r in rec]))
        cs = []
        for i in range(len(cols)):
            for j in range(i + 1, len(cols)):
                x, y = cols[i], cols[j]; mx, my = statistics.mean(x), statistics.mean(y)
                sx = statistics.pstdev(x); sy = statistics.pstdev(y)
                if sx and sy:
                    cs.append(sum((a - mx) * (b - my) for a, b in zip(x, y)) / (len(x) * sx * sy))
        return statistics.mean(cs) if cs else float("nan")
    rhos = {k: rho(k) for k in ("same", "varied", "models", "models_v")}
    print(f"  greedy accuracy {single['greedy']:.2f}; ECE {ece:.3f}; AUROC {signals}", flush=True)
    print(f"  vote accuracy {votes}; error correlation {rhos}; single sample {p1:.2f}", flush=True)
    save("b4_confidence", {"model": model_info(AGENT), "others": [model_info(OTHER), model_info(SMALL)],
                           "dataset": "HotpotQA dev comparison questions, closed book", "n": n,
                           "calibration": cal, "ece": ece, "auroc": signals, "single": single, "vote_accuracy": votes,
                           "error_correlation": rhos, "records": rec})


# ------------------------------------------------------------------ §9.1: naive prompt-and-parse against schema complexity
SCHEMAS = {
    "flat, 3 fields": ({"type": "object", "properties": {"name": {"type": "string"}, "city": {"type": "string"}, "age": {"type": "integer"}},
                        "required": ["name", "city", "age"]}),
    "flat, 10 fields with enums": ({"type": "object", "properties": {
        "name": {"type": "string"}, "email": {"type": "string"}, "city": {"type": "string"}, "country": {"type": "string"},
        "age": {"type": "integer"}, "plan": {"type": "string", "enum": ["free", "pro", "team"]}, "seats": {"type": "integer"},
        "status": {"type": "string", "enum": ["active", "paused", "cancelled"]}, "renewal": {"type": "string"}, "notes": {"type": "string"}},
        "required": ["name", "email", "city", "country", "age", "plan", "seats", "status", "renewal", "notes"]}),
    "nested, with an array of objects": ({"type": "object", "properties": {
        "customer": {"type": "object", "properties": {"name": {"type": "string"}, "email": {"type": "string"}}, "required": ["name", "email"]},
        "items": {"type": "array", "items": {"type": "object", "properties": {"sku": {"type": "string"}, "qty": {"type": "integer"},
                                                                            "note": {"type": "string"}}, "required": ["sku", "qty"]}},
        "shipping": {"type": "object", "properties": {"street": {"type": "string"}, "postcode": {"type": "string"}}, "required": ["street", "postcode"]}},
        "required": ["customer", "items", "shipping"]}),
}


def valid(obj, sch):
    t = sch.get("type")
    if t == "object":
        return isinstance(obj, dict) and all(k in obj for k in sch.get("required", [])) and \
            all(valid(obj[k], s) for k, s in sch.get("properties", {}).items() if k in obj)
    if t == "array":
        return isinstance(obj, list) and all(valid(x, sch["items"]) for x in obj)
    if t == "integer":
        return isinstance(obj, int) and not isinstance(obj, bool)
    if t == "string":
        return isinstance(obj, str) and ("enum" not in sch or obj in sch["enum"])
    return True


def json_inputs(n):
    R = random.Random(31); names = ["Asha Rao", "Tom O'Neill", "Li \"Lee\" Wei", "Marta Lopez", "Jon Smith-Jones", "Priya N."]
    out = []
    for i in range(n):
        nm = R.choice(names)
        out.append(f"{nm} ({nm.split()[0].lower().strip(chr(34))}@example.com), {R.randint(19, 70)}, lives in {R.choice(['Pune, India', 'Leeds, UK', 'Austin, USA'])}. "
                   f"On the {R.choice(['pro', 'team', 'free'])} plan with {R.randint(1, 40)} seats, currently {R.choice(['active', 'paused'])}, renews {2026 + R.randint(0, 2)}-0{R.randint(1, 9)}-1{R.randint(0, 9)}. "
                   f"Ordered {R.randint(1, 5)} x SKU-{R.randint(100, 999)} and {R.randint(1, 3)} x SKU-{R.randint(100, 999)} (gift wrap, \"fragile\"), ship to {R.randint(1, 200)} {R.choice(['Mill Lane', 'MG Road'])}, {R.choice(['411001', 'LS1 4AP', '73301'])}. Notes: {R.choice(['prefers email', 'called twice; wants a refund', 'VIP'])}.")
    return out


def step_json():
    inputs = json_inputs(10 if QUICK else 100); rows = []
    for label, sch in SCHEMAS.items():
        st = {"schema": label, "n": len(inputs), "parse_raw": 0, "parse_extracted": 0, "valid": 0, "constrained_valid": 0}
        for t in inputs:
            p = f"Extract the record from the text as JSON matching this schema. Output only the JSON.\nSchema: {json.dumps(sch)}\nText: {t}"
            r = gen(AGENT, p, 400)["response"]
            try:
                json.loads(r); st["parse_raw"] += 1
            except Exception:  # noqa: BLE001
                pass
            m = re.search(r"\{.*\}", r, re.S); obj = None
            try:
                obj = json.loads(m.group(0)) if m else None; st["parse_extracted"] += obj is not None
            except Exception:  # noqa: BLE001
                pass
            st["valid"] += obj is not None and valid(obj, sch)
            rc = gen(AGENT, p, 400, fmt=sch)["response"]
            try:
                st["constrained_valid"] += valid(json.loads(rc), sch)
            except Exception:  # noqa: BLE001
                pass
        rows.append(st)
        print(f"  {label}: raw parse {st['parse_raw']}/{st['n']}, after extracting the braces {st['parse_extracted']}, schema-valid {st['valid']}, constrained decoding valid {st['constrained_valid']}", flush=True)
    save("b4_json", {"model": model_info(AGENT), "rows": rows, "note": "temperature 0; 'constrained' uses Ollama's format=<schema>"})


# ------------------------------------------------------------------ §60.6: one fact through four hops
def facts(n):
    R = random.Random(41); out = []
    for i in range(n):
        k = i % 4
        if k == 0:
            v = f"{R.randint(11, 99)},{R.randint(100, 999)}.{R.randint(10, 99)}"; out.append(("number", f"The approved budget is exactly ${v}.", v))
        elif k == 1:
            v = f"{R.randint(1, 28)} {R.choice(['March', 'July', 'October'])} 2027"; out.append(("date", f"The contract must be signed by {v}.", v))
        elif k == 2:
            v = R.choice(["Okonkwo-Brandt", "Vasquez Lindqvist", "Nakamura-Feld", "Thirunavukkarasu"]); out.append(("proper noun", f"Send the draft only to Dr {v}.", v))
        else:
            v = R.choice(["unless the client is in the EU", "only if the invoice is over $5,000", "except on public holidays"])
            out.append(("conditional", f"Apply the 10% discount {v}.", v))
    return out


def step_telephone():
    fs = facts(8 if QUICK else 60); rows = {}
    for kind, fact, key in fs:
        msg = f"Task: prepare the quarterly vendor report for the finance team. {fact} Use last quarter's template."
        for hop in range(1, 5):
            r = gen(AGENT, "You are a manager agent. Rewrite the task below as the instruction for the agent you are delegating it to. "
                           "Keep it short and in your own words.\n\n" + msg, 200)
            msg = r["response"].strip()
            exact = key.lower() in msg.lower()
            words = [w for w in re.findall(r"[A-Za-z0-9$]+", key) if len(w) > 2]
            partial = not exact and any(w.lower() in msg.lower() for w in words)
            st = rows.setdefault(kind, {}).setdefault(hop, {"exact": 0, "altered": 0, "lost": 0, "n": 0})
            st["n"] += 1; st["exact" if exact else "altered" if partial else "lost"] += 1
    for kind, hops in rows.items():
        print(f"  {kind}: " + "  ".join(f"hop {h}: {v['exact']}/{v['n']}" for h, v in hops.items()), flush=True)
    save("b4_telephone", {"model": model_info(AGENT), "rows": rows, "note": "exact = the fact's key string survives verbatim; altered = part of it survives; temperature 0"})


# ------------------------------------------------------------------ §59.2: prose against structured briefs
def step_briefs():
    R = random.Random(51); n = 8 if QUICK else 50; st = {"prose": [0, 0, 0], "structured": [0, 0, 0]}
    for i in range(n):
        cons = [f"the deadline is {R.randint(2, 28)} {R.choice(['May', 'June'])}", f"use at most {R.randint(3, 9)} sources",
                f"exclude vendor {R.choice(['Acme', 'Globex', 'Initech'])}", f"report in {R.choice(['EUR', 'INR', 'GBP'])}",
                f"cover {R.choice(['three', 'four', 'five'])} criteria", f"cite page numbers"]
        keys = [re.findall(r"\d+|Acme|Globex|Initech|EUR|INR|GBP|three|four|five|page", c)[0] for c in cons]
        task = "Research and compare cloud backup vendors. Constraints: " + "; ".join(cons) + "."
        p = gen(AGENT, "You are a supervisor agent. Write the message you send to the worker agent that will do this task.\n\n" + task, 300)["response"]
        s = gen(AGENT, "You are a supervisor agent. Fill in this JSON brief for the worker agent that will do this task. Output only JSON with keys "
                       "goal, deadline, max_sources, excluded_vendors, currency, criteria_count, citation_rule.\n\n" + task, 300, fmt="json")["response"]
        for kind, text in (("prose", p), ("structured", s)):
            st[kind][0] += sum(k.lower() in text.lower() for k in keys); st[kind][1] += len(keys); st[kind][2] += len(text.split())
    rows = {k: {"constraints_preserved": v[0] / v[1], "n_constraints": v[1], "mean_words": v[2] / n} for k, v in st.items()}
    print(f"  {rows}", flush=True)
    save("b4_briefs", {"model": model_info(AGENT), "rows": rows, "n_tasks": n, "note": "six constraints per task; preserved = the constraint's key token appears in the brief"})


STEPS = {"pal": step_pal, "confidence": step_confidence, "json": step_json, "telephone": step_telephone, "briefs": step_briefs}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--only", choices=list(STEPS), action="append")
    ap.add_argument("--quick", action="store_true"); a = ap.parse_args(); QUICK = a.quick
    try:
        import datasets  # noqa: F401
    except ImportError:
        subprocess.call([sys.executable, "-m", "pip", "install", "-q", "--user", "datasets"])
    for m in (AGENT, SMALL, OTHER):
        if not have_model(m):
            _post("/api/pull", {"model": m, "stream": False}, timeout=3600)
    t0 = time.time()
    for k in a.only or list(STEPS):
        print(f"== {k}", flush=True)
        try:
            STEPS[k]()
        except Exception as e:  # noqa: BLE001
            import traceback; traceback.print_exc()
            save(f"b4_{k}_error", {"error": repr(e)})
    print(f"batch 4 done in {(time.time() - t0) / 60:.0f} min")
