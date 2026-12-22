# agent.py: the smallest thing that is honestly an agent.
import pathlib, subprocess
from model import Message, complete   # provider adapter, built in Chapter 9

ROOT = pathlib.Path(".").resolve()
MODEL = "your-model-id"

def list_dir(path="."):
    target = (ROOT / path).resolve()
    return "\n".join(sorted(p.name + ("/" if p.is_dir() else "")
                            for p in target.iterdir()))

def read_file(path, start=1, end=200):
    lines = (ROOT / path).resolve().read_text().splitlines()
    return "\n".join(f"{i}: {line}"
                     for i, line in enumerate(lines[start - 1:end], start))

def search(pattern):
    done = subprocess.run(["grep", "-rn", "--include=*.py", pattern, str(ROOT)],
                          capture_output=True, text=True, timeout=10)
    return done.stdout[:4000] or "no matches"

TOOLS = {"list_dir": list_dir, "read_file": read_file, "search": search}
