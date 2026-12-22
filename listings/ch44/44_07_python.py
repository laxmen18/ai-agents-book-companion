def test_parser_never_raises(self):
    self.assertGreaterEqual(len(MALFORMED), 25)
    for path in MALFORMED:
        with self.subTest(shape=path.stem):
            result = parse_model_output(path.read_text(encoding="utf-8"))
            self.assertIsInstance(result, (Completion, ParseFailed))   # never an exception
            self.assertIsInstance(result, ParseFailed, "this shape is not usable")
            self.assertTrue(result.why)
