"""Batch 3: retrieval (Chapters 6, 47, 49) on public datasets, on the PC.

    python batch3.py [--quick] [--only latency|mmr|multihop]

Data: BEIR SciFact (5,183 abstracts, 300 test queries) and HotpotQA dev, distractor
setting, downloaded with Hugging Face `datasets` into HF_HOME. Embedder: nomic-embed-text
through Ollama. Reranker: cross-encoder/ms-marco-MiniLM-L-6-v2 on the CPU (sentence-transformers).
"""
from __future__ import annotations
import argparse, json, math, os, random, re, statistics, subprocess, sys, time
import common
from common import generate, model_info, save, _post, have_model

AGENT = "llama3.2:3b"; EMBED = "nomic-embed-text"; RERANK = "cross-encoder/ms-marco-MiniLM-L-6-v2"
QUICK = False


def pip(*pkgs, extra=()):
    subprocess.call([sys.executable, "-m", "pip", "install", "-q", "--user", *extra, *pkgs])


def ensure_packages():
    try:
        import numpy, datasets  # noqa: F401
    except ImportError:
        pip("numpy", "datasets")
    try:
        import faiss  # noqa: F401
    except ImportError:
        pip("faiss-cpu")
    try:
        import sentence_transformers  # noqa: F401
    except ImportError:
        pip("torch", extra=("--index-url", "https://download.pytorch.org/whl/cpu"))
        pip("sentence-transformers")


def embed(texts, prefix):
    import numpy as np
    out = []
    for i in range(0, len(texts), 64):
        out += _post("/api/embed", {"model": EMBED, "input": [prefix + t[:2000] for t in texts[i:i + 64]],
                                    "keep_alive": "30m"})["embeddings"]
    v = np.array(out, dtype="float32"); v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
    return v


def wilson(k, n, z=1.96):
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    p = k / n; d = 1 + z * z / n; c = p + z * z / (2 * n); h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return p, (c - h) / d, (c + h) / d


# ------------------------------------------------------------------ data
def scifact():
    from datasets import load_dataset
    cache = common.RESULTS / "b3_scifact_vecs.npy"
    corpus = load_dataset("BeIR/scifact", "corpus")["corpus"]
    queries = load_dataset("BeIR/scifact", "queries")["queries"]
    qrels = load_dataset("BeIR/scifact-qrels")["test"]
    docs = [(str(r["_id"]), (r["title"] + ". " + r["text"]).strip()) for r in corpus]
    qtext = {str(r["_id"]): r["text"] for r in queries}
    rel = {}
    for r in qrels:
        if int(r["score"]) > 0:
            rel.setdefault(str(r["query-id"]), set()).add(str(r["corpus-id"]))
    qs = [(q, qtext[q], rel[q]) for q in sorted(rel) if q in qtext]
    return docs, qs


def hotpot(n):
    from datasets import load_dataset
    try:
        ds = load_dataset("hotpotqa/hotpot_qa", "distractor", split="validation")
    except Exception:  # noqa: BLE001
        ds = load_dataset("hotpot_qa", "distractor", split="validation", trust_remote_code=True)
    rows = [r for r in ds if r["type"] == "bridge"]
    random.Random(42).shuffle(rows)
    return rows[:n]


# ------------------------------------------------------------------ §6.4: one retrieval step, timed
def step_latency():
    import numpy as np, faiss
    from sentence_transformers import CrossEncoder
    docs, qs = scifact()
    if QUICK:
        docs, qs = docs[:800], qs[:10]
    texts = [t for _, t in docs]
    t0 = time.perf_counter(); dv = embed(texts, "search_document: "); t_index = time.perf_counter() - t0
    index = faiss.IndexHNSWFlat(dv.shape[1], 32, faiss.METRIC_INNER_PRODUCT); index.hnsw.efSearch = 128
    index.add(dv)
    ce = CrossEncoder(RERANK, device="cpu")
    ce.predict([("warm", "up")] * 8)
    emb_ms, ann_ms, rr_ms = [], [], []
    for _, q, _ in qs[:100]:
        t = time.perf_counter(); v = embed([q], "search_query: "); emb_ms.append(1000 * (time.perf_counter() - t))
        t = time.perf_counter(); _, I = index.search(v, 100); ann_ms.append(1000 * (time.perf_counter() - t))
        pairs = [(q, texts[i]) for i in I[0] if i >= 0]
        t = time.perf_counter(); ce.predict(pairs, batch_size=32); rr_ms.append(1000 * (time.perf_counter() - t))
    p = lambda xs, q: sorted(xs)[int(q * (len(xs) - 1))]
    rows = [{"stage": s, "p50_ms": p(x, .5), "p95_ms": p(x, .95)} for s, x in
            (("query embedding (GPU, through Ollama)", emb_ms), ("HNSW search, top 100", ann_ms), ("cross-encoder rerank, 100 pairs, CPU", rr_ms))]
    for r in rows:
        print(f"  {r['stage']}: p50 {r['p50_ms']:.1f} ms  p95 {r['p95_ms']:.1f} ms", flush=True)
    save("b3_latency", {"corpus": "BEIR SciFact", "docs": len(docs), "queries": len(emb_ms), "index_build_s": t_index,
                        "embedder": model_info(EMBED), "reranker": RERANK, "rows": rows, "faiss": "IndexHNSWFlat M=32 efSearch=128"})


# ------------------------------------------------------------------ §47.2: MMR on a corpus with near-duplicates
def step_mmr():
    import numpy as np
    docs, qs = scifact()
    if QUICK:
        qs = qs[:20]
    # every relevant document gets two near-copies (as versioned or mirrored documents do), plus 2,000
    # unrelated abstracts as background; a copy counts as its original for recall
    rnd = random.Random(9); need = set().union(*(r for _, _, r in qs))
    bg = [d for d in docs if d[0] not in need]; rnd.shuffle(bg)
    base = [d for d in docs if d[0] in need] + bg[:2000]
    corpus = []
    for i, t in base:
        corpus.append((i, t))
        if i in need:
            sents = re.split(r"(?<=\.)\s+", t)
            corpus.append((i, " ".join(sents[:-1]) if len(sents) > 2 else t + " (revised)"))
            corpus.append((i, "Updated version. " + t))
    ids = [i for i, _ in corpus]
    dv = embed([t for _, t in corpus], "search_document: ")
    qv = embed([q for _, q, _ in qs], "search_query: ")
    rows = []
    for lam in (1.0, 0.85, 0.7, 0.5, 0.3):
        rec, distinct = [], []
        for v, (_, _, rel) in zip(qv, qs):
            sims = dv @ v; cand = list(np.argsort(-sims)[:50]); sel = []
            while cand and len(sel) < 5:
                if not sel:
                    j = cand[0]
                else:
                    red = np.max(dv[cand] @ dv[sel].T, axis=1)
                    j = cand[int(np.argmax(lam * sims[cand] - (1 - lam) * red))]
                sel.append(j); cand.remove(j)
            got = {ids[j] for j in sel}
            rec.append(len(got & rel) / len(rel)); distinct.append(len(got))
        rows.append({"lambda": lam, "recall_at_5": statistics.mean(rec), "distinct_in_top5": statistics.mean(distinct)})
        print(f"  lambda {lam}: recall@5 {rows[-1]['recall_at_5']:.3f}  distinct {rows[-1]['distinct_in_top5']:.2f}", flush=True)
    save("b3_mmr", {"corpus": "BEIR SciFact test queries; each relevant abstract plus two near-copies, 2,000 background abstracts",
                    "queries": len(qs), "embedder": model_info(EMBED), "rows": rows})


# ------------------------------------------------------------------ §49: a multi-hop loop on HotpotQA
def _norm(s):
    s = s.lower(); s = re.sub(r"\b(a|an|the)\b", " ", s); s = re.sub(r"[^a-z0-9 ]", " ", s)
    return " ".join(s.split())


def correct(pred, gold):
    p, g = _norm(pred), _norm(gold)
    return bool(g) and (p == g or (len(g) > 2 and f" {g} " in f" {p} "))


VARIANTS = {
    "search again": "",
    "+ failed queries listed": "Queries already tried (do not repeat them): {tried}\n",
    "+ entities named": "Queries already tried (do not repeat them): {tried}\nIf the evidence names a person, place, work or organisation that the question depends on, search for it by name.\n",
    "+ verbatim instruction": "Queries already tried (do not repeat them): {tried}\nIf the evidence names a person, place, work or organisation that the question depends on, search for it by name, copying the name exactly as written in the evidence.\n",
}


def run_question(q, corpus_ids, corpus_txt, dv, max_hops, variant, k=3):
    import numpy as np
    seen, tried, evidence, wasted, toks = [], [], [], 0, 0
    query = q; t0 = time.perf_counter(); first = None
    for hop in range(1, max_hops + 1):
        v = embed([query], "search_query: ")[0]
        top = [int(i) for i in np.argsort(-(dv @ v))[:k]]
        if first is None:
            first = [corpus_ids[i] for i in top]
        new = [i for i in top if i not in seen]
        wasted += not new; seen += new; tried.append(query)
        evidence += [corpus_txt[i] for i in new]
        ev = "\n".join(f"- {e[:600]}" for e in evidence[-9:])
        last = hop == max_hops
        p = (f"Question: {q}\n\nEvidence found so far:\n{ev}\n\n"
             + (VARIANTS[variant].format(tried="; ".join(f'\"{t}\"' for t in tried)) if not last else "")
             + ("Answer the question in a few words, using the evidence. Reply as JSON: {\"answer\": \"...\"}" if last else
                "If the evidence is enough, reply as JSON {\"answer\": \"...\"} with a short answer. "
                "Otherwise reply as JSON {\"search\": \"...\"} with the next search query."))
        r = generate(AGENT, p, 60, num_ctx=6144, options={"temperature": 0, "seed": 7})
        toks += r.get("prompt_eval_count", 0) + r.get("eval_count", 0)
        m = re.search(r"\{.*\}", r["response"], re.S)
        try:
            obj = json.loads(m.group(0)) if m else {}
        except Exception:  # noqa: BLE001
            obj = {}
        if "answer" in obj or last:
            return {"answer": str(obj.get("answer", r["response"]))[:200], "hops": hop, "wasted": wasted,
                    "tokens": toks, "seconds": time.perf_counter() - t0, "first": first, "seen": [corpus_ids[i] for i in seen]}
        query = str(obj.get("search") or q)
    return {}


def step_multihop():
    rows_q = hotpot(30 if QUICK else 150)
    corpus_ids, corpus_txt = [], []
    for r in hotpot(300) if not QUICK else rows_q:                  # a shared pool: 300 questions' paragraphs
        for title, sents in zip(r["context"]["title"], r["context"]["sentences"]):
            if title not in corpus_ids:
                corpus_ids.append(title); corpus_txt.append(f"{title}: " + "".join(sents))
    dv = embed(corpus_txt, "search_document: ")
    out = {"pool_paragraphs": len(corpus_ids), "questions": len(rows_q)}
    # variants at a 4-hop limit
    var_rows = []; results4 = None
    for name in VARIANTS:
        res = [run_question(r["question"], corpus_ids, corpus_txt, dv, 4, name) for r in rows_q]
        ok = [correct(x["answer"], r["answer"]) for x, r in zip(res, rows_q)]
        hops = [x["hops"] for x in res]; wasted = sum(x["wasted"] for x in res) / max(1, sum(hops))
        var_rows.append({"variant": name, "accuracy": sum(ok), "n": len(ok), "median_hops": statistics.median(hops), "wasted_share": wasted})
        print(f"  {name}: acc {sum(ok)}/{len(ok)}  median hops {statistics.median(hops)}  wasted {wasted:.0%}", flush=True)
        results4 = (res, ok)
    out["variants"] = var_rows
    # first-hop failures, on the last variant
    res, ok = results4; fails = [(x, r) for x, r, o in zip(res, rows_q, ok) if not o]
    sup = lambda r: set(r["supporting_facts"]["title"])
    first_miss = sum(1 for x, r in fails if not (set(x["first"]) & sup(r)))
    out["failures"] = len(fails); out["first_hop_failures"] = first_miss
    print(f"  failures {len(fails)}, of which first-hop retrieved no supporting paragraph: {first_miss}", flush=True)
    # max hops
    hop_rows = []
    for H in ((1, 2, 4) if QUICK else (1, 2, 3, 4, 6, 8)):
        res = [run_question(r["question"], corpus_ids, corpus_txt, dv, H, "+ verbatim instruction") for r in rows_q]
        ok = sum(correct(x["answer"], r["answer"]) for x, r in zip(res, rows_q))
        hop_rows.append({"max_hops": H, "accuracy": ok, "n": len(rows_q), "median_hops": statistics.median(x["hops"] for x in res),
                         "tokens_mean": statistics.mean(x["tokens"] for x in res), "latency_p50_s": statistics.median(x["seconds"] for x in res)})
        print(f"  max {H}: acc {ok}/{len(rows_q)}  hops {hop_rows[-1]['median_hops']}  tokens {hop_rows[-1]['tokens_mean']:.0f}  p50 {hop_rows[-1]['latency_p50_s']:.1f}s", flush=True)
    out["max_hops"] = hop_rows
    save("b3_multihop", {"model": model_info(AGENT), "embedder": model_info(EMBED), "dataset": "HotpotQA dev, distractor, bridge questions",
                         "retrieval": "dense, top 3 per hop, over the pooled paragraphs of 300 questions", **out,
                         "scoring": "normalised exact match or gold answer contained in the prediction"})


STEPS = {"latency": step_latency, "mmr": step_mmr, "multihop": step_multihop}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--only", choices=list(STEPS), action="append")
    ap.add_argument("--quick", action="store_true"); a = ap.parse_args(); QUICK = a.quick
    ensure_packages()
    for m in (AGENT, EMBED):
        if not have_model(m):
            _post("/api/pull", {"model": m, "stream": False}, timeout=3600)
    t0 = time.time()
    for k in a.only or list(STEPS):
        print(f"== {k}", flush=True)
        try:
            STEPS[k]()
        except Exception as e:  # noqa: BLE001
            import traceback; traceback.print_exc()
            save(f"b3_{k}_error", {"error": repr(e)})
    print(f"batch 3 done in {(time.time() - t0) / 60:.0f} min")
