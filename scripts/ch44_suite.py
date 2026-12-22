#!/usr/bin/env python3
"""Sections 44.8 and 44.9: the shape of this repository's own test suite.

    python3 scripts/ch44_suite.py

Runs every test once and sorts it by what it needed, which is measured and
not declared: a test that built a state store ran the durable runtime; a
test that called a model fake and built no store ran an agent loop; a test
that did neither is a unit test. The tests that hold the book to the code,
the properties, and the test of the crash suite are counted on their own.

The times are wall clock on whatever machine runs this.
"""
import pathlib
import sys
import time
import unittest

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "ref"), str(HERE / "fixtures"), str(HERE)]
sys.modules.pop("trace", None)

import fakes                                                # noqa: E402
import store as store_module                                # noqa: E402

USED = {"store": 0, "model": 0}


def _count(cls, method, key):
    real = getattr(cls, method)

    def counted(self, *a, **kw):
        USED[key] += 1
        return real(self, *a, **kw)
    setattr(cls, method, counted)


_count(store_module.SqliteStateStore, "__init__", "store")
for transport in (fakes.ScriptedTransport, fakes.PolicyTransport, fakes.ReplayTransport):
    _count(transport, "__call__", "model")

SPECIAL = [
    ("the book against the code", lambda t: "test_listings" in t or "test_tool_block_snapshot" in t
     or "test_tokens_have_not_grown" in t or "test_appB" in t or "test_ch25" in t
     or "test_ch05" in t or "test_arithmetic" in t or "test_ch88" in t or "test_ch89" in t),
    ("properties and contracts", lambda t: ".Properties." in t or ".Contracts." in t
     or ".Garbage." in t),
    ("tests of the tests", lambda t: "mutations" in t or "comes_back" in t),
]


def kind(test_id: str) -> str:
    for label, match in SPECIAL:
        if match(test_id):
            return label
    if USED["store"]:
        return "integration: the durable runtime"
    if USED["model"]:
        return "integration: a loop and a scripted model"
    return "unit"


def tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from tests(item)
        else:
            yield item


def main() -> None:
    suite = unittest.defaultTestLoader.discover(str(HERE), pattern="test_*.py",
                                                top_level_dir=str(HERE))
    rows: dict[str, list[float]] = {}
    failed = 0
    t_all = time.perf_counter()
    for test in tests(suite):
        USED["store"] = USED["model"] = 0
        result = unittest.TestResult()
        t0 = time.perf_counter()
        unittest.TestSuite([test]).run(result)      # a suite, so class fixtures are built
        took = time.perf_counter() - t0
        if result.skipped:
            continue
        failed += len(result.failures) + len(result.errors)
        rows.setdefault(kind(test.id()), []).append(took)
    total = sum(len(v) for v in rows.values())
    print(f"{total} tests, {time.perf_counter() - t_all:.0f} s, {failed} failing; "
          f"python {sys.version.split()[0]}; no network, no key\n")
    print(f"{'kind':44} {'tests':>6} {'share':>7} {'seconds':>9}")
    order = ["unit", "integration: a loop and a scripted model",
             "integration: the durable runtime"] + [label for label, _ in SPECIAL]
    for label in order:
        took = rows.get(label, [])
        print(f"{label:44} {len(took):>6} {len(took) / total:>7.0%} {sum(took):>9.1f}")


if __name__ == "__main__":
    main()
