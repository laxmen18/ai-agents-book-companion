"""POST /imports: upload a CSV of order lines."""
from util.parse import deprecated_parse as parse_legacy


def handle_upload(body: str) -> tuple[int, dict]:
    rows = [parse_legacy(l) for l in body.splitlines() if l]
    return 200, {"rows": len(rows)}


def handle_preview(body: str) -> tuple[int, dict]:
    first = body.splitlines()[0]
    return 200, {"preview": parse_legacy(first)}
