def tests_for(changed: set[str], graph: ModuleGraph,
              index: TestIndex) -> tuple[set[str], Confidence]:
    """Tests whose transitive imports reach any changed module."""
    reachable = set(changed)
    frontier = set(changed)
    while frontier:                       # reverse-import closure
        nxt = {m for f in frontier for m in graph.importers(f)} - reachable
        reachable |= nxt
        frontier = nxt

    selected = {t for t in index.all_tests()
                if index.imports_of(t) & reachable}

    # Anything the static graph cannot see forces the full suite.
    if index.has_dynamic_loading(reachable) or index.uses_fixtures_globally():
        return index.all_tests(), Confidence.FULL_SUITE_REQUIRED
    return selected | index.always_run(), Confidence.SELECTED
