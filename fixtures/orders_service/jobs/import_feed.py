"""Nightly import of supplier feeds."""
from util.parse import deprecated_parse, parse_record


def import_supplier_a(lines):
    return [deprecated_parse(l) for l in lines]


def import_supplier_b(lines):
    return [parse_record(l) for l in lines]


def import_supplier_c(lines):
    out = []
    for l in lines:
        out.append(deprecated_parse(l))
    return out
