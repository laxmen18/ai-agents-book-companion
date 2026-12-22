"""Shared helpers for the measurements run on the author's PC (RTX 3060, Ollama).

Standard library only. Every result is written with the machine, the Ollama
version and the exact model digest, so a table in the book can say what it ran on.
"""
from __future__ import annotations
import json, os, platform, random, re, statistics, subprocess, threading, time, uuid
import urllib.request
from pathlib import Path

HOST = os.environ.get("OLLAMA_URL", "http://localhost:11434")
HERE = Path(__file__).resolve().parent
BOOK = HERE.parent.parent
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)


def _post(path: str, body: dict, timeout: float = 1800) -> dict:
    req = urllib.request.Request(HOST + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def _get(path: str) -> dict:
    with urllib.request.urlopen(HOST + path, timeout=30) as r:
        return json.loads(r.read())


def generate(model: str, prompt: str, num_predict: int, *, num_ctx: int = 8192,
             options: dict | None = None, think: bool | None = None, system: str | None = None) -> dict:
    """One non-streaming call. Durations come back in nanoseconds from Ollama itself."""
    opts = {"num_predict": num_predict, "num_ctx": num_ctx, "temperature": 0.0, "seed": 7}
    opts.update(options or {})
    body = {"model": model, "prompt": prompt, "stream": False, "options": opts, "keep_alive": "30m"}
    if think is not None:
        body["think"] = think
    if system:
        body["system"] = system
    return _post("/api/generate", body)


def generate_stream(model: str, prompt: str, num_predict: int, *, num_ctx: int = 8192,
                    options: dict | None = None, think: bool | None = None) -> dict:
    """Streaming call: measures time to first token on the client side."""
    opts = {"num_predict": num_predict, "num_ctx": num_ctx, "temperature": 0.0, "seed": 7}
    opts.update(options or {})
    body = {"model": model, "prompt": prompt, "stream": True, "options": opts, "keep_alive": "30m"}
    if think is not None:
        body["think"] = think
    req = urllib.request.Request(HOST + "/api/generate", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter(); ttft = None; last = {}
    with urllib.request.urlopen(req, timeout=1800) as r:
        for line in r:
            if not line.strip():
                continue
            msg = json.loads(line)
            if ttft is None and (msg.get("response") or msg.get("thinking")):
                ttft = time.perf_counter() - t0
            if msg.get("done"):
                last = msg
    total = time.perf_counter() - t0
    return {"ttft_s": ttft if ttft is not None else total, "total_s": total,
            "prompt_eval_count": last.get("prompt_eval_count", 0), "eval_count": last.get("eval_count", 0),
            "prompt_eval_duration": last.get("prompt_eval_duration", 0), "eval_duration": last.get("eval_duration", 0)}


def chat_tools(model: str, messages: list[dict], tools: list[dict], *, num_ctx: int = 8192) -> dict:
    """OpenAI-compatible endpoint, the wire format of section 9.4.2 (Provider A)."""
    body = {"model": model, "messages": messages, "tools": tools, "temperature": 0.0, "seed": 7}
    return _post("/v1/chat/completions", body)


def model_info(model: str) -> dict:
    try:
        tags = {m["name"]: m for m in _get("/api/tags").get("models", [])}
        m = tags.get(model) or tags.get(model + ":latest") or {}
        return {"name": model, "digest": m.get("digest", "")[:12], "size_bytes": m.get("size"),
                "details": m.get("details", {})}
    except Exception as e:  # noqa: BLE001
        return {"name": model, "error": str(e)}


def have_model(model: str) -> bool:
    names = {m["name"] for m in _get("/api/tags").get("models", [])}
    return model in names or (model + ":latest") in names


def sysinfo() -> dict:
    info = {"os": platform.platform(), "python": platform.python_version(), "cpu": platform.processor()}
    try:
        info["ollama"] = _get("/api/version").get("version")
    except Exception as e:  # noqa: BLE001
        info["ollama"] = f"unreachable: {e}"
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                              "--format=csv,noheader"], capture_output=True, text=True, timeout=20).stdout
        info["gpu"] = out.strip()
    except Exception:  # noqa: BLE001
        info["gpu"] = "nvidia-smi not found"
    if platform.system() == "Windows":
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_Processor).Name"], capture_output=True, text=True, timeout=20).stdout
            if out.strip():
                info["cpu"] = out.strip()
        except Exception:  # noqa: BLE001
            pass
    info["env"] = {k: v for k, v in os.environ.items() if k.startswith("OLLAMA_")}
    return info


_WORDS: list[str] = []


def _corpus() -> list[str]:
    """Real prose from the manuscript as filler, so prompts tokenize like text, not noise."""
    global _WORDS
    if not _WORDS:
        txt = []
        for p in sorted((BOOK / "manuscript").glob("ch3*_*.md"))[:8]:
            txt.append(re.sub(r"[`#*|\[\]]", " ", p.read_text(encoding="utf-8")))
        _WORDS = " ".join(txt).split()
    return _WORDS


def filler(model: str, target_tokens: int, *, seed: int = 0, num_ctx: int | None = None) -> str:
    """Prose of about `target_tokens` tokens for this model's tokenizer, calibrated once."""
    words = _corpus()
    n = int(target_tokens * 0.72)
    for _ in range(3):
        start = (seed * 7919) % max(1, len(words) - n - 1)
        text = " ".join((words * (1 + n // len(words) + 1))[start:start + n])
        got = generate(model, text, 1, num_ctx=num_ctx or target_tokens + 2048)["prompt_eval_count"]
        if abs(got - target_tokens) / target_tokens < 0.03:
            return text
        n = int(n * target_tokens / max(got, 1))
    return text


def nonce() -> str:
    return f"[request {uuid.uuid4().hex[:12]}]\n"


def pct(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    if not xs:
        return float("nan")
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def save(name: str, payload: dict) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    p = RESULTS / f"{name}_{stamp}.json"
    payload = {"name": name, "when": time.strftime("%Y-%m-%d %H:%M:%S %z"), "system": sysinfo(), **payload}
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"  saved {p.relative_to(BOOK)}")
    return p
