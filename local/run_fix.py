"""Re-run the long-context steps with one request slot (OLLAMA_NUM_PARALLEL=1).

With 8 slots Ollama reserves KV cache for 8 copies of an 18k-30k context, which does
not fit in 6 GB: layers spill to the CPU (2 tok/s decode) or the load fails (HTTP 500).
A second server on port 11435 runs with 1 slot; concurrency stays on the 8-slot server.
"""
import os, subprocess, sys, time, urllib.request
from datetime import datetime
HERE = os.path.dirname(os.path.abspath(__file__)); RES = os.path.join(HERE, "results")
LOG = os.path.join(RES, "run_fix_log.txt")
def log(m):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {m}"; print(line, flush=True)
    open(LOG, "a", encoding="utf-8").write(line + "\n")
def up(port):
    try: urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=3); return True
    except Exception: return False
if os.name == "nt":
    import ctypes; ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
done = lambda: "ALL DONE" in open(os.path.join(RES, "run_all_log.txt"), encoding="utf-8").read()
while not done():
    log("waiting for batch 1 to finish"); time.sleep(120)
time.sleep(30)  # batch 1 ended long ago; the 8-slot server has unloaded
EXE = "D:\\Ollama\\ollama.exe" if os.path.exists("D:\\Ollama\\ollama.exe") else "ollama"
env1 = dict(os.environ, OLLAMA_HOST="127.0.0.1:11435", OLLAMA_MODELS="D:\\ollama\\models", OLLAMA_NUM_PARALLEL="1")
srv = subprocess.Popen([EXE, "serve"], env=env1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
for _ in range(60):
    if up(11435): break
    time.sleep(2)
log("one-slot server up" if up(11435) else "one-slot server FAILED")
def run(args, url, par):
    env = dict(os.environ, OLLAMA_URL=url, OLLAMA_NUM_PARALLEL=par, HF_HOME="D:\\hf", PYTHONUNBUFFERED="1")
    log("start " + " ".join(args) + f" ({url}, parallel {par})")
    with open(os.path.join(RES, "fix_log.txt"), "a", encoding="utf-8") as f:
        rc = subprocess.call([sys.executable, "-u", "batch1.py"] + args, cwd=HERE, stdout=f, stderr=subprocess.STDOUT, env=env)
    log(f"end rc={rc}")
for step in ["ch74quant", "ch73", "ch74cpu", "ch10", "ch11"]:
    run(["--only", step], "http://127.0.0.1:11435", "1")
srv.terminate(); time.sleep(10)
run(["--only", "ch74conc"], "http://localhost:11434", "8")
log("FIX DONE")
