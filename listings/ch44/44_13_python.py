def test_regression(self):
    self.assertGreaterEqual(len(REGRESSIONS), 3)
    for path in REGRESSIONS:
        case = json.loads(path.read_text(encoding="utf-8"))
        with self.subTest(case=case["id"]):
            model.clear_routes()
            state, store = regress.replay(case)
            self.assertEqual(regress.verdict(case, state, store), [],
                             case["what_went_wrong"])
