def test_tool_block_snapshot(self):
    for fixture, registry in registries().items():
        with self.subTest(fixture=fixture):
            rendered = json.dumps(registry.definitions(), indent=1, sort_keys=True) + "\n"
            golden = GOLDEN / f"tools.{fixture.replace(', ', '-').replace(' ', '_')}.json"
            if UPDATE or not golden.exists():
                golden.write_text(rendered, encoding="utf-8")
            self.assertEqual(
                rendered, golden.read_text(encoding="utf-8"),
                f"the tool block of {fixture!r} changed. That is a prompt change: it "
                f"alters behaviour and empties the prefix cache (30.7.3). If it is meant, "
                f"run the tests with UPDATE_GOLDEN=1 and review the diff of {golden.name}.")
