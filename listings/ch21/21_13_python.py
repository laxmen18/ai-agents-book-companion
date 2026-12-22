CEILING = {Effect.READ: 120, Effect.WRITE: 160, Effect.DESTRUCTIVE: 220}

def test_tool_definitions_fit_budget():
    over = []
    for tool in REGISTRY.all():
        n = count_tokens(json.dumps(tool.definition(), sort_keys=True))
        if n > CEILING[tool.effect.klass]:
            over.append(f"{tool.name}: {n} > {CEILING[tool.effect.klass]}")
    assert not over, "tool definitions over budget:\n" + "\n".join(over)

def test_total_block_fits_budget():
    total = count_tokens(json.dumps(REGISTRY.definitions(), sort_keys=True))
    assert total < 6000, f"tool block is {total} tokens on every request"
