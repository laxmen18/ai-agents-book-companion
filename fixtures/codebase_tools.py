"""codebase_tools.py: the three tools of section 1.5.1, as registry Tools.

Pure Python (no grep subprocess) so the fixtures run the same everywhere.
Three switches reproduce the tool-design fixes argued in the text:

    narrow_search=True   section 11.4.2: refuse to return a shrug of matches
    helpful_errors=True  section 11.6.3: ERROR / CAUSE / NEXT with suggestions
    suggest_similar=True section 9.5.3: an empty search names similar identifiers

`informative=True` turns on all three; it is the "variant" of section 19.6.
"""
from __future__ import annotations

import difflib
import pathlib
import re

from tools import Tool, ToolRegistry
from agent import tool_error


def _words(s: str) -> list[str]:
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", s)
    return [w for w in re.split(r"[^A-Za-z0-9]+", s.lower()) if w]


def make_registry(root: str | pathlib.Path, *, narrow_search: bool = False,
                  helpful_errors: bool = False, suggest_similar: bool = False,
                  informative: bool = False, max_matches: int = 20) -> ToolRegistry:
    if informative:
        narrow_search = helpful_errors = suggest_similar = True
    root = pathlib.Path(root).resolve()

    def inside(path: str) -> pathlib.Path:
        target = (root / path).resolve()
        if root != target and root not in target.parents:
            raise PermissionError(f"path escapes the repository: {path!r}")
        return target

    def all_files() -> list[str]:
        return sorted(str(p.relative_to(root)) for p in root.rglob("*.py"))

    def list_dir(path: str = ".") -> str:
        target = inside(path)
        return "\n".join(sorted(p.name + ("/" if p.is_dir() else "")
                                for p in target.iterdir()
                                if p.name != "__pycache__"))

    def read_file(path: str, start: int = 1, end: int = 200) -> str:
        target = inside(path)
        if not target.is_file():
            if helpful_errors:
                close = difflib.get_close_matches(path, all_files(), n=3, cutoff=0.6)
                parent = str(pathlib.PurePosixPath(path).parent)
                return tool_error(
                    "read_file failed", because=f"no file at {path!r}",
                    now_what=(f"the closest existing paths are {', '.join(close)}. "
                              if close else "") +
                             f'Use list_dir("{parent}") to see the directory.')
            raise FileNotFoundError(f"[Errno 2] No such file or directory: {path!r}")
        lines = target.read_text(encoding="utf-8").splitlines()
        return "\n".join(f"{i}: {line}"
                         for i, line in enumerate(lines[start - 1:end], start))

    def similar_identifiers(pattern: str, limit: int = 6) -> list[str]:
        want = _words(pattern)
        if not want:
            return []
        vocab = set()
        for rel in all_files():
            vocab.add(pathlib.PurePosixPath(rel).stem)
            vocab.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}",
                                    (root / rel).read_text(encoding="utf-8")))
        scored = []
        for ident in vocab:
            words = _words(ident)
            hit = sum(any(min(len(w), len(x)) >= 3 and (w.startswith(x) or x.startswith(w))
                          for w in words) for x in want)
            if hit:
                scored.append((-hit, len(ident), ident))
        return [i for *_, i in sorted(scored)[:limit]]

    def search(pattern: str) -> str:
        hits = []
        for rel in all_files():
            for n, line in enumerate((root / rel).read_text(encoding="utf-8")
                                     .splitlines(), 1):
                if pattern in line:
                    hits.append(f"{rel}:{n}: {line.strip()}")
        if not hits:
            if suggest_similar:
                similar = similar_identifiers(pattern)
                if similar:
                    return (f"no matches for {pattern!r}; the repository contains these "
                            f"similar identifiers: {', '.join(similar)}")
            return "no matches"
        if narrow_search and len(hits) > max_matches:
            files = sorted({h.split(":", 1)[0] for h in hits})
            return (f"{len(hits)} matches in {len(files)} files, too many to show; "
                    f"narrow the pattern. Files: {', '.join(files)}")
        return "\n".join(hits)[:4000]

    return ToolRegistry([
        Tool("list_dir", "List a directory of the repository.",
             {"type": "object", "properties": {"path": {"type": "string"}},
              "additionalProperties": False}, list_dir),
        Tool("read_file", "Read lines start..end of a file, with line numbers.",
             {"type": "object",
              "properties": {"path": {"type": "string"},
                             "start": {"type": "integer", "default": 1},
                             "end": {"type": "integer", "default": 200}},
              "required": ["path"], "additionalProperties": False}, read_file),
        Tool("search", "Search the repository for a literal string. Returns "
             "matching lines with file and line number.",
             {"type": "object", "properties": {"pattern": {"type": "string"}},
              "required": ["pattern"], "additionalProperties": False}, search),
    ])


ORDERS_SERVICE = pathlib.Path(__file__).parent / "orders_service"
