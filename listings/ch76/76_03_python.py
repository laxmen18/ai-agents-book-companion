# ci/check_prompts.py: static checks on every changed prompt file.
import re, sys
from pathlib import Path

VOLATILE = re.compile(r"\{(now|time|timestamp|step|run_id|request_id)\}")

def check(path: Path, previous: str | None) -> list[str]:
    meta, body = parse_front_matter(path.read_text())
    errors = []
    used = set(re.findall(r"\{(\w+)\}", body))
    declared = set(meta["variables"])
    if used - declared:
        errors.append(f"undeclared variables: {sorted(used - declared)}")
    if declared - used:
        errors.append(f"declared but unused: {sorted(declared - used)}")
    boundary = body.find("{" + meta["cache_boundary_after"] + "}")
    above = body[:boundary] if boundary >= 0 else body
    if VOLATILE.search(above):
        errors.append("volatile variable above the cache boundary (section 30.7.2)")
    if previous is not None and meta["version"] == parse_front_matter(previous)[0]["version"]:
        errors.append("content changed but version did not")
    if not meta.get("eval_suites"):
        errors.append("no eval_suites declared")
    return errors

if __name__ == "__main__":
    failures = {p: e for p in map(Path, sys.argv[1:])
                if (e := check(p, git_show_previous(p)))}
    for p, errs in failures.items():
        print(f"{p}:\n  " + "\n  ".join(errs))
    sys.exit(1 if failures else 0)
