"""Parsing helpers for the legacy CSV feeds."""
import warnings


def parse_record(line: str) -> dict:
    fields = [f.strip() for f in line.split(";")]
    return {"id": fields[0], "sku": fields[1], "qty": int(fields[2])}


def deprecated_parse(line: str) -> dict:
    """Old comma-separated format. Use parse_record."""
    warnings.warn("deprecated_parse is deprecated; use parse_record", DeprecationWarning)
    fields = [f.strip() for f in line.split(",")]
    return {"id": fields[0], "sku": fields[1], "qty": int(fields[2])}
