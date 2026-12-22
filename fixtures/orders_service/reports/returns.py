"""Returns report."""
from util.parse import deprecated_parse
from util.parse import deprecated_parse as parse_legacy


def returned_units(lines) -> int:
    return sum(deprecated_parse(l)["qty"] for l in lines)


def returns_by_sku(lines):
    out = {}
    for l in lines:
        r = parse_legacy(l)
        out[r["sku"]] = out.get(r["sku"], 0) + r["qty"]
    return out


def returns_preview(line: str) -> dict:
    return parse_legacy(line)
