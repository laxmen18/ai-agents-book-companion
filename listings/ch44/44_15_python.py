def test_tokens_have_not_grown(self):
    golden = GOLDEN / "refund_tokens.json"
    now = self.tokens()
    if UPDATE or not golden.exists():
        golden.write_text(json.dumps(now, indent=1) + "\n", encoding="utf-8")
    was = json.loads(golden.read_text(encoding="utf-8"))
    self.assertEqual(now["steps"], was["steps"])
    self.assertLessEqual(now["input_tokens"], was["input_tokens"] * 1.10,
                         "this run reads more than 10% more than it did. Nothing fails "
                         "when that happens, and the bill goes up. If it is meant, run "
                         "the tests with UPDATE_GOLDEN=1.")
