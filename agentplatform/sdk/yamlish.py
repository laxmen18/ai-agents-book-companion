"""yamlish.py: the subset of YAML that agent files use (section 96.7.1).

Block mappings and block lists (of scalars or of mappings) by indentation, `#` comments, flow mappings
`{a: 1, b: 2}` and flow lists `[a, b]` on one line, and plain or quoted
scalars. Anchors, multi-line strings and tags are refused, not guessed at:
an agent file that needs them is too clever to review. The repository is
standard library only, so this replaces a YAML package; a product team's
SDK may use a real one, and `tests/test_ch96.py` checks the two agree on
the book's files.
"""
from __future__ import annotations

import re
from typing import Any

_NUM = re.compile(r"^-?\d+(\.\d+)?$")


class YamlError(ValueError):
    pass


def _strip_comment(line: str) -> str:
    out, quote = [], None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def scalar(text: str) -> Any:
    t = text.strip()
    if t == "" or t in ("~", "null"):
        return None
    if t[0] in "\"'" and t[-1] == t[0] and len(t) >= 2:
        return t[1:-1]
    if t in ("true", "false"):
        return t == "true"
    if _NUM.match(t):
        return float(t) if "." in t else int(t)
    if t.startswith("{"):
        return _flow_map(t)
    if t.startswith("["):
        return _flow_list(t)
    if t[0] in "&*!|>":
        raise YamlError(f"unsupported YAML feature in {t!r}")
    return t


def _split_flow(body: str) -> list[str]:
    parts, depth, cur, quote = [], 0, [], None
    for ch in body:
        if quote:
            if ch == quote:
                quote = None
            cur.append(ch)
            continue
        if ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return [p.strip() for p in parts]


def _flow_map(t: str) -> dict:
    if not t.endswith("}"):
        raise YamlError(f"unterminated flow mapping {t!r}")
    out = {}
    for part in _split_flow(t[1:-1]):
        key, sep, value = part.partition(":")
        if not sep:
            raise YamlError(f"expected key: value in {part!r}")
        out[key.strip()] = scalar(value)
    return out


def _flow_list(t: str) -> list:
    if not t.endswith("]"):
        raise YamlError(f"unterminated flow list {t!r}")
    return [scalar(p) for p in _split_flow(t[1:-1])]


def _open_brackets(text: str) -> int:
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
    return depth


def loads(text: str) -> Any:
    lines = []
    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise YamlError(f"line {n}: tabs in indentation")
        line = _strip_comment(raw)
        if lines and _open_brackets(lines[-1][1]) > 0:      # a flow collection continues
            ind, text, first = lines[-1]
            lines[-1] = (ind, text + " " + line.strip(), first)
            continue
        if line.strip() and line.strip() != "---":
            lines.append((len(line) - len(line.lstrip(" ")), line.strip(), n))
    value, rest = _block(lines, 0, lines[0][0] if lines else 0)
    if rest != len(lines):
        raise YamlError(f"line {lines[rest][2]}: unexpected indentation")
    return value


def _block(lines, i: int, indent: int) -> tuple[Any, int]:
    if i >= len(lines):
        return None, i
    if lines[i][1].startswith("- "):
        return _list(lines, i, indent)
    return _map(lines, i, indent)


def _list(lines, i: int, indent: int) -> tuple[list, int]:
    out = []
    while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("- "):
        item = lines[i][1][2:].strip()
        if re.match(r"^[\w.\-]+:(\s|$)", item):         # "- key: value" starts a mapping
            # Re-read the item as a mapping indented two past the dash, which is
            # where its continuation lines sit (as in policy files, 101.3).
            lines[i] = (indent + 2, item, lines[i][2])
            value, i = _map(lines, i, indent + 2)
            out.append(value)
            continue
        out.append(scalar(item))
        i += 1
    return out, i


def _map(lines, i: int, indent: int) -> tuple[dict, int]:
    out: dict[str, Any] = {}
    while i < len(lines) and lines[i][0] == indent:
        _, text, n = lines[i]
        key, sep, value = text.partition(":")
        if not sep or text.startswith("- "):
            raise YamlError(f"line {n}: expected 'key: value', got {text!r}")
        key = key.strip()
        if key in out:
            raise YamlError(f"line {n}: duplicate key {key!r}")
        value = value.strip()
        i += 1
        if value:
            out[key] = scalar(value)
        elif i < len(lines) and lines[i][0] > indent:
            out[key], i = _block(lines, i, lines[i][0])
        else:
            out[key] = None
    return out, i
