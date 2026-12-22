#!/usr/bin/env python3
"""Batch 1 of the book's local measurements: hardware and serving, plus the two
existing harness scripts. Run on the author's PC with Ollama running.

    python batch1.py                 # everything, in order (several hours)
    python batch1.py --only ch10     # one step: ch10 ch73 ch74cpu ch74quant ch74conc ch11 ch19
    python batch1.py --quick         # tiny sizes, to check the setup works (minutes)

Each step writes results/<step>_<time>.json. Nothing here needs the internet
once the models are pulled (see README_PC.md).
"""
from __future__ import annotations
import argparse, concurrent.futures as cf, json, os, random, statistics, subprocess, sys, time
from pathlib import Path
from common import (BOOK, HERE, RESULTS, chat_tools, filler, generate, generate_stream,
                    have_model, model_info, nonce, pct, save)

# Sized for an RTX 3060 Laptop GPU (6 GB): every timing run must fit entirely in video memory.
AGENT = "llama3.2:3b"                  # main local agent model: tool calling, no hidden reasoning, 2 GB at 4-bit
REASONER = "qwen3:1.7b"                # local reasoning model (thinking on); fits an 18k context in 6 GB
SMALL = "llama3.2:1b"                  # small model of the same family as AGENT
QUANTS = ["llama3.2:3b-instruct-fp16", "llama3.2:3b-instruct-q8_0",
          "llama3.2:3b-instruct-q4_K_M", "llama3.2:3b-instruct-q3_K_M"]
QUICK = False


def need(*models):
    missing = [m for m in models if not have_model(m)]
    if missing:
        print("  missing models, run:", "  ".join(f"ollama pull {m}" for m in missing))
        return False
    return True


# ---- section 10.1: three call shapes ---------------------------------------
def step_ch10():
    if not need(AGENT, REASONER):
        return
    reps = 1 if QUICK else 5
    scale = 0.1 if QUICK else 1.0
    shapes = [("Tool-call step", AGENT, 18000, 40, None),
              ("Reasoning step", REASONER, 18000, 4200, True),
              ("Final answer", AGENT, 20000, 600, None)]
    rows = []
    for name, model, n_in, n_out, think in shapes:
        n_in = int(n_in * scale)
        base = filler(model, n_in, num_ctx=n_in + n_out + 1024)
        ask = ("\n\nRewrite the material above as a numbered list of 40 detailed points, "
               "two or three full sentences each. Do not stop before point 40." if n_out >= 600 else
               "\n\nCall the next tool. Reply with one short JSON object only.")
        samples = []
        for r in range(reps):
            s = generate_stream(model, nonce() + base + ask, int(n_out * (0.1 if QUICK else 1)),
                                num_ctx=n_in + n_out + 1024, think=think)
            samples.append(s)
        rows.append({"shape": name, "model": model, "target_input": n_in, "target_output": n_out,
                     "input_tokens": statistics.median(x["prompt_eval_count"] for x in samples),
                     "output_tokens": statistics.median(x["eval_count"] for x in samples),
                     "ttft_s_p50": statistics.median(x["ttft_s"] for x in samples),
                     "decode_s_p50": statistics.median(x["eval_duration"] / 1e9 for x in samples),
                     "runs": samples})
        print(f"  {name}: ttft {rows[-1]['ttft_s_p50']:.2f}s decode {rows[-1]['decode_s_p50']:.2f}s")
    save("ch10_call_shapes", {"models": [model_info(AGENT), model_info(REASONER)], "rows": rows})


# ---- section 73.3: prefix caching and time to first token -------------------
def step_ch73():
    model = AGENT
    if not need(model):
        return
    sizes = [5000, 15000] if QUICK else [5000, 15000, 30000]      # 60k does not fit in 6 GB
    reps = 1 if QUICK else 5
    rows = []
    for n in sizes:
        ctx = n + 1024
        prefix = filler(model, n - 2000, seed=1, num_ctx=ctx)
        unc, cac = [], []
        for r in range(reps):
            tail = filler(model, 2000, seed=10 + r, num_ctx=ctx)   # same num_ctx: a different one reloads the model
            unc.append(generate_stream(model, nonce() + prefix + tail, 8, num_ctx=ctx)["ttft_s"])
            stable = "[session 0001]\n" + prefix
            generate(model, stable + "warm", 1, num_ctx=ctx)            # put the prefix in the cache
            cac.append(generate_stream(model, stable + tail, 8, num_ctx=ctx)["ttft_s"])
        rows.append({"prompt_tokens": n, "ttft_uncached_p50": statistics.median(unc),
                     "ttft_cached_p50": statistics.median(cac), "uncached": unc, "cached": cac})
        print(f"  {n}: uncached {rows[-1]['ttft_uncached_p50']:.2f}s cached {rows[-1]['ttft_cached_p50']:.2f}s")
    save("ch73_prefix_cache", {"model": model_info(model), "rows": rows,
                               "note": "cached = same prefix as the previous call, only the last 2,000 tokens new"})


# ---- section 74.4: CPU prefill and decode -----------------------------------
def step_ch74cpu():
    if not need(SMALL, AGENT):
        return
    rows = []
    for model in (SMALL, AGENT):
        for where, opts in (("GPU", {}), ("CPU", {"num_gpu": 0})):
            n = 500 if QUICK else 2000
            base = filler(model, n, num_ctx=n + 512)
            out = [generate(model, nonce() + base + "\n\nOne sentence summary:", 64 if not QUICK else 8,
                            num_ctx=n + 512, options=opts) for _ in range(1 if QUICK else 3)]
            pre = [o["prompt_eval_count"] / (o["prompt_eval_duration"] / 1e9) for o in out]
            dec = [o["eval_count"] / (o["eval_duration"] / 1e9) for o in out if o.get("eval_duration")]
            rows.append({"model": model, "device": where, "prefill_tok_s": statistics.median(pre),
                         "decode_tok_s": statistics.median(dec) if dec else None})
            print(f"  {model} {where}: prefill {rows[-1]['prefill_tok_s']:.0f} tok/s decode {rows[-1]['decode_tok_s']}")
    save("ch74_cpu_gpu", {"models": [model_info(SMALL), model_info(AGENT)], "rows": rows})


# ---- section 74.3: quantization ---------------------------------------------
TOOLS = [
    {"type": "function", "function": {"name": "get_order", "description": "Look up an order by its id.",
     "parameters": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"]}}},
    {"type": "function", "function": {"name": "refund", "description": "Refund part of an order.",
     "parameters": {"type": "object", "properties": {"order_id": {"type": "string"},
                    "amount_cents": {"type": "integer"}, "reason": {"type": "string"}},
                    "required": ["order_id", "amount_cents"]}}},
    {"type": "function", "function": {"name": "search_kb", "description": "Search the help articles.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"},
                    "limit": {"type": "integer"}}, "required": ["query"]}}},
]


def _tool_prompts(n: int) -> list[tuple[str, str, dict]]:
    rnd = random.Random(3); out = []
    for i in range(n):
        oid = f"A{rnd.randint(10000, 99999)}"
        k = i % 3
        if k == 0:
            out.append((f"What is the status of order {oid}?", "get_order", {"order_id": str}))
        elif k == 1:
            c = rnd.randint(100, 9000)
            out.append((f"Refund {c / 100:.2f} dollars on order {oid}, the item arrived broken.",
                        "refund", {"order_id": str, "amount_cents": int}))
        else:
            out.append((f"How do I change my delivery address? Show me up to {rnd.randint(2, 6)} articles.",
                        "search_kb", {"query": str}))
    return out


def _valid(resp: dict, name: str, req: dict) -> bool:
    try:
        calls = resp["choices"][0]["message"].get("tool_calls") or []
        if len(calls) != 1 or calls[0]["function"]["name"] != name:
            return False
        args = calls[0]["function"]["arguments"]
        args = json.loads(args) if isinstance(args, str) else args
        return all(k in args and isinstance(args[k], t) for k, t in req.items())
    except Exception:  # noqa: BLE001
        return False


def _needles(model: str, n: int, ctx_tokens: int) -> float:
    rnd = random.Random(5); ok = 0
    for i in range(n):
        name, code = f"Vendor-{rnd.randint(100, 999)}", f"{rnd.randint(100000, 999999)}"
        hay = filler(model, ctx_tokens, seed=i, num_ctx=ctx_tokens + 1024).split()
        pos = int(len(hay) * rnd.random())
        hay.insert(pos, f" The access code for {name} is {code}. ")
        q = " ".join(hay) + f"\n\nWhat is the access code for {name}? Answer with the digits only."
        out = generate(model, q, 12, num_ctx=ctx_tokens + 1024)["response"]
        ok += code in out
    return ok / n


def step_ch74quant():
    if not need(*QUANTS):
        return
    n_tool = 12 if QUICK else 120
    n_hay, hay = (2, 4000) if QUICK else (20, 16000)
    rows = []
    for m in QUANTS:
        prompts = _tool_prompts(n_tool)
        valid = sum(_valid(chat_tools(m, [{"role": "user", "content": p}], TOOLS), name, req)
                    for p, name, req in prompts) / n_tool
        ret = _needles(m, n_hay, hay)
        rows.append({"model": m, "tool_call_valid": valid, "n_tool": n_tool,
                     f"retrieval_{hay // 1000}k": ret, "n_retrieval": n_hay, "info": model_info(m)})
        print(f"  {m}: tool-call valid {valid:.3f}, retrieval@{hay // 1000}k {ret:.2f}")
    save("ch74_quant", {"rows": rows, "note": "temperature 0, seed 7; Llama 3.2 3B; the 16-bit run spills into system RAM on a 6 GB GPU, which slows it but does not change its answers"})


# ---- section 74.5: throughput against concurrency ---------------------------
def step_ch74conc():
    # 8 slots x 3k context of the 3B model spills out of 6 GB (measured: per-stream decode halves),
    # so the concurrency table uses the 1B model, which fits with room to spare.
    import common as _c
    model = SMALL
    _c.HOST = os.environ.get("CONC_URL", _c.HOST)
    if not need(model):
        return
    par = int(os.environ.get("CONC_PARALLEL", os.environ.get("OLLAMA_NUM_PARALLEL", "1")))
    levels = [c for c in (1, 2, 4, 8) if c <= max(par, 1)]
    if par < 8:
        print(f"  OLLAMA_NUM_PARALLEL is {par}; restart Ollama with it set to 8 for the full table (README_PC.md)")
    n_in, n_out = (800, 32) if QUICK else (2000, 150)
    base = filler(model, n_in, num_ctx=3072)
    rows = []
    for c in levels:
        jobs = c * (2 if QUICK else 6)
        t0 = time.perf_counter()
        with cf.ThreadPoolExecutor(c) as ex:
            res = list(ex.map(lambda _: generate_stream(model, nonce() + base + "\n\nNext step, briefly:",
                                                        n_out, num_ctx=3072), range(jobs)))
        wall = time.perf_counter() - t0
        rows.append({"concurrency": c, "steps_per_s": jobs / wall,
                     "ttft_p50": pct([r["ttft_s"] for r in res], .5), "ttft_p95": pct([r["ttft_s"] for r in res], .95),
                     "ms_per_output_token": statistics.median(1000 * r["eval_duration"] / 1e9 / max(r["eval_count"], 1) for r in res)})
        print(f"  c={c}: {rows[-1]['steps_per_s']:.2f} steps/s ttft p50 {rows[-1]['ttft_p50']:.2f}s")
    save("ch74_concurrency", {"model": model_info(model), "input_tokens": n_in, "output_tokens": n_out, "rows": rows})


# ---- the existing harness scripts, pointed at Ollama ------------------------
def _script(name: str, args: list[str]):
    env = dict(os.environ, OPENAI_API_KEY="ollama")
    cmd = [sys.executable, str(HERE.parent / "scripts" / name), "--endpoint",
           os.environ.get("OLLAMA_URL", "http://localhost:11434") + "/v1/chat/completions", "--model", AGENT, *args]
    print("  running", " ".join(cmd[1:]))
    t0 = time.time()
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=HERE.parent, env=env)
    save(name.replace(".py", "") + ("_" + args[1] if args[:1] == ["--variant"] else ""),
         {"model": model_info(AGENT), "argv": cmd[1:], "seconds": time.time() - t0,
          "returncode": p.returncode, "stdout": p.stdout, "stderr": p.stderr[-4000:]})


def step_ch11():
    if need(AGENT):
        _script("ch11_trace.py", ["--runs", "2" if QUICK else "20"])


def step_ch19():
    if need(AGENT):
        n = "1" if QUICK else "10"
        _script("ch19_compare.py", ["--variant", "tools", "--n", n, "--concurrency", "1"])
        _script("ch19_compare.py", ["--variant", "planner", "--n", n, "--concurrency", "1"])



# ---- section 74.4 (fixed): retrieval by needle position ----------------------
def step_ch74needle():
    """Needle-in-haystack at 16k with the position recorded (the first version did not record it)."""
    if not need(*QUANTS):
        return
    ctx = 4000 if QUICK else 16000
    fracs = [0.05, 0.25, 0.5, 0.75, 0.95]
    seeds = range(1 if QUICK else 4)
    rows = []
    for m in QUANTS:
        runs = []
        for sd in seeds:
            for f in fracs:
                rnd = random.Random(1000 * sd + int(f * 100))
                name, code = f"Vendor-{rnd.randint(100, 999)}", f"{rnd.randint(100000, 999999)}"
                try:
                    hay = filler(m, ctx, seed=sd, num_ctx=ctx + 1024).split()
                except Exception as e:  # noqa: BLE001
                    runs.append({"frac": f, "seed": sd, "found": None, "error": repr(e)}); continue
                pos = int(len(hay) * f)
                hay.insert(pos, f"\n\nThe access code for {name} is {code}.\n\n")
                q = " ".join(hay) + f"\n\nWhat is the access code for {name}? Answer with the digits only."
                try:
                    r = generate(m, q, 12, num_ctx=ctx + 1024)
                except Exception as e:  # noqa: BLE001
                    runs.append({"frac": f, "seed": sd, "found": None, "error": repr(e)}); continue
                runs.append({"frac": f, "seed": sd, "found": code in r["response"],
                             "prompt_tokens": r.get("prompt_eval_count"), "response": r["response"][:40]})
        ok = [x for x in runs if x["found"] is not None]
        by = {f: (sum(x["found"] for x in ok if x["frac"] == f) / max(1, sum(1 for x in ok if x["frac"] == f)))
              for f in fracs}
        rows.append({"model": m, "by_position": by, "overall": sum(x["found"] for x in ok) / max(1, len(ok)),
                     "errors": len(runs) - len(ok),
                     "runs": runs, "info": model_info(m)})
        print(f"  {m}: " + "  ".join(f"{int(f*100)}%:{v:.2f}" for f, v in by.items())
              + f"  (prompt tokens {ok[0]['prompt_tokens'] if ok else '-'}, errors {len(runs) - len(ok)})")
    save("ch74_needle", {"rows": rows, "context_tokens": ctx,
                         "note": "temperature 0, seed 7; position = fraction of the context before the fact"})

STEPS = {"ch10": step_ch10, "ch73": step_ch73, "ch74cpu": step_ch74cpu, "ch74quant": step_ch74quant, "ch74needle": step_ch74needle,
         "ch74conc": step_ch74conc, "ch11": step_ch11, "ch19": step_ch19}

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=list(STEPS), action="append")
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    QUICK = a.quick
    gate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "GO_BATCH1")
    if not QUICK and not a.only:
        print("Waiting for approval to start the full run (results/GO_BATCH1)", flush=True)
        while not os.path.exists(gate):
            time.sleep(30)
        print("Approved; full run starting", flush=True)
    for k in a.only or list(STEPS):
        print(f"== {k}")
        try:
            STEPS[k]()
        except Exception as e:  # noqa: BLE001
            print(f"  {k} failed: {e!r}")
            save(f"{k}_error", {"error": repr(e)})
    extra = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "EXTRA_AFTER_CH10")
    if a.only == ["ch10"] and os.path.exists(extra):
        os.environ.update({"CONC_URL": "http://localhost:11434", "CONC_PARALLEL": "8"})
        for k in open(extra).read().split():
            print(f"== {k} (extra)")
            if k == "ch74conc":          # free the one-slot server's VRAM before the 8-slot run
                import common as _c, json as _j, urllib.request as _u
                try:
                    with _u.urlopen(_c.HOST + "/api/ps", timeout=10) as r:
                        for m in _j.load(r).get("models", []):
                            _u.urlopen(_u.Request(_c.HOST + "/api/generate", data=_j.dumps(
                                {"model": m["name"], "keep_alive": 0}).encode(),
                                headers={"Content-Type": "application/json"}), timeout=60).read()
                            print(f"  unloaded {m['name']}")
                except Exception as e:  # noqa: BLE001
                    print(f"  unload failed: {e!r}")
                time.sleep(5)
            try:
                STEPS[k]()
            except Exception as e:  # noqa: BLE001
                print(f"  {k} failed: {e!r}")
                save(f"{k}_error", {"error": repr(e)})
