def test_schema_and_handler_agree(self):
    for fixture, tool in every_tool():
        with self.subTest(fixture=fixture, tool=tool.name):
            for args in generate_valid(tool.schema, n=50):        # schema says yes
                self.assertEqual(violations(tool.schema, args), [])
                self.assertTrue(binds(tool, args),
                                f"schema permits {args}, handler cannot take it")
            for why, args in generate_invalid(tool.schema, n=50):  # schema says no
                self.assertTrue(violations(tool.schema, args),
                                f"schema forbids {why}, validator accepts {args}")
            self.assertEqual(disagreements(tool), [])
