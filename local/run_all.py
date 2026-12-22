"""Hands-off driver: wait for models, keep the PC awake, run quick check then batch 1."""
import ctypes, json, os, subprocess, sys, time, urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__)); RES = os.path.join(HERE, "results")
LOG = os.path.join(RES, "run_all_log.txt")
MODELS = ["llama3.2:3b", "llama3.2:1b", "qwen3:1.7b", "llama3.2:3b-instruct-fp16",
          "llama3.2:3b-instruct-q8_0", "llama3.2:3b-instruct-q4_K_M", "llama3.2:3b-instruct-q3_K_M"]

def log(msg):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f: f.write(line + "\n")

def have():
    try:
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=5) as r:
            names = {m["name"] for m in json.load(r)["models"]}
        return [m for m in MODELS if m not in names and m + ":latest" not in names]
    except Exception as e:
        return MODELS

def run(args, out):
    log("start " + " ".join(args))
    env = dict(os.environ, OLLAMA_NUM_PARALLEL="8", HF_HOME="D:\\hf", PYTHONUNBUFFERED="1")
    with open(os.path.join(RES, out), "a", encoding="utf-8") as f:
        rc = subprocess.call([sys.executable, "-u"] + args, cwd=HERE, stdout=f, stderr=subprocess.STDOUT, env=env)
    log(f"end {args[0]} rc={rc}")
    return rc

if os.name == "nt":  # keep the system (not the display) awake while this runs
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)

def up():
    try:
        urllib.request.urlopen("http://localhost:11434/api/version", timeout=3); return True
    except Exception:
        return False

EXE = "D:\\Ollama\\ollama.exe" if os.path.exists("D:\\Ollama\\ollama.exe") else "ollama"
if not up():
    log("starting Ollama server")
    subprocess.Popen([EXE, "serve"], env=dict(os.environ, OLLAMA_MODELS="D:\\ollama\\models", OLLAMA_NUM_PARALLEL="8"),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(60):
        if up(): break
        time.sleep(2)
log("waiting for models")
while (missing := have()):
    log("missing: " + ", ".join(missing))
    for m in missing:
        log("pull " + m)
        subprocess.call([EXE, "pull", m], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(5)
log("all models present")
ql = os.path.join(RES, "quick_log.txt")
if os.path.exists(ql) and "QUICK RUN FINISHED" in open(ql, encoding="utf-8", errors="ignore").read():
    log("quick run already done; skipping")
else:
    run(["batch1.py", "--quick"], "quick_log.txt")
    with open(ql, "a") as f: f.write("QUICK RUN FINISHED\n")
with open(os.path.join(RES, "batch1_log.txt"), "a") as f: f.write(f"Batch 1 started {datetime.now()}\n")
run(["batch1.py"], "batch1_log.txt")
run(["ch05_tokenizers.py"], "batch1_log.txt")
with open(os.path.join(RES, "batch1_log.txt"), "a") as f: f.write(f"BATCH 1 FINISHED {datetime.now()}\n")
log("ALL DONE")
