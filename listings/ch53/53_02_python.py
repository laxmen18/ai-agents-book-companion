def apply_block(src: str, search: str, replace: str) -> ApplyResult:
    n = src.count(search)
    if n == 1:
        return ApplyResult.ok(src.replace(search, replace, 1))
    if n == 0:
        return ApplyResult.no_match(closest_lines(src, search))   # help the model
    return ApplyResult.ambiguous(n, locations(src, search))
