"""Run one batch script against a one-slot Ollama server (port 11435), keeping the PC awake.

    python run_batch.py batch2.py [--quick]
"""
import os, subprocess, sys, time, urllib.request
from datetime import datetime
HERE = os.path.dirname(os.path.abspath(__file__)); RES = os.path.join(HERE, "results")
script = sys.argv[1]; extra = sys.argv[2:]
tag = os.path.splitext(script)[0]
LOG = os.path.join(RES, f"run_{tag}_log.txt")
def log(m):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {m}"; print(line, flush=True)
    open(LOG, "a", encoding="utf-8").write(line + "\n")
def up():
    try: urllib.request.urlopen("http://127.0.0.1:11435/api/version", timeout=3); return True
    except Exception: return False
if os.name == "nt":
    import ctypes; ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)
wait = os.environ.get("WAIT_LOG")
while wait and not (os.path.exists(wait) and "BATCH DONE" in open(wait, encoding="utf-8").read()):
    print("waiting for the previous batch to finish", flush=True); time.sleep(60)
EXE = "D:\\Ollama\\ollama.exe" if os.path.exists("D:\\Ollama\\ollama.exe") else "ollama"
srv = None
if not up():
    env1 = dict(os.environ, OLLAMA_HOST="127.0.0.1:11435", OLLAMA_MODELS="D:\\ollama\\models", OLLAMA_NUM_PARALLEL="1")
    srv = subprocess.Popen([EXE, "serve"], env=env1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(60):
        if up(): break
        time.sleep(2)
log("one-slot server up" if up() else "one-slot server FAILED")
env = dict(os.environ, OLLAMA_URL="http://127.0.0.1:11435", OLLAMA_NUM_PARALLEL="1", HF_HOME="D:\\hf", PYTHONUNBUFFERED="1")
log(f"start {script} {' '.join(extra)}")
with open(os.path.join(RES, f"{tag}_log.txt"), "a", encoding="utf-8") as f:
    rc = subprocess.call([sys.executable, "-u", script] + extra, cwd=HERE, stdout=f, stderr=subprocess.STDOUT, env=env)
log(f"end rc={rc}")
nxt = os.path.join(RES, f"NEXT_AFTER_{tag}")
if os.path.exists(nxt):          # chain the next batch if one is queued (written only after approval)
    for line in open(nxt).read().split("\n"):
        if line.strip():
            log("chained: " + line)
            with open(os.path.join(RES, f"{os.path.splitext(line.split()[0])[0]}_log.txt"), "a", encoding="utf-8") as f:
                rc = subprocess.call([sys.executable, "-u"] + line.split(), cwd=HERE, stdout=f, stderr=subprocess.STDOUT, env=env)
            log(f"chained end rc={rc}")
if srv: srv.terminate()
log("BATCH DONE")
