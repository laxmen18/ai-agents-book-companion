"""Sales reports built from archived feeds."""
from util.parse import deprecated_parse as parse_legacy
from util.parse import deprecated_parse as legacy_parse


def weekly_units(lines) -> int:
    return sum(parse_legacy(l)["qty"] for l in lines)


def top_skus(lines, n=10):
    counts = {}
    for l in lines:
        r = legacy_parse(l)
        counts[r["sku"]] = counts.get(r["sku"], 0) + r["qty"]
    return sorted(counts, key=counts.get, reverse=True)[:n]


def archive_summary(lines):
    rows = [legacy_parse(l) for l in lines]
    return {"rows": len(rows)}
