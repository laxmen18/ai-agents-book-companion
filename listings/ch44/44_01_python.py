CASES = [
    # arguments                                what must be true of the result
    ({"path": "api/orders.py"},                gives(contains="def order_view")),
    ({"path": "../../etc/passwd"},             failed("PermissionError")),
    ({"path": "api/missing.py"},               failed("FileNotFoundError")),
    ({"path": "big/table.py"},                 at_most(lines=200)),
    ({"path": "big/table.py", "end": 5_000},   at_most(lines=5_000)),
    ({},                                       refused_by_schema("missing 'path'")),
    ({"path": "api/orders.py", "start": "1"},  refused_by_schema("'start' should be integer")),
    ({"path": "api/orders.py", "lines": 20},   refused_by_schema("unknown argument 'lines'")),
]


def test_read_file(self):
    for args, expect in CASES:
        with self.subTest(args=args):
            out = self.plane.execute(ToolCall("c", "read_file", args), cap_for(self.registry))
            self.assertTrue(expect(out), out[:200])
