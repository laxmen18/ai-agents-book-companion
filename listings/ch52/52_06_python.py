def references(symbol: str, ctx) -> str:
    locs = ctx.lsp.references(resolve(symbol, ctx), include_declaration=False)
    if len(locs) > 40:
        by_dir = Counter(dirname(l.path) for l in locs)
        return (f"{len(locs)} references. By directory: "
                + ", ".join(f"{d} ({n})" for d, n in by_dir.most_common(6))
                + "\nNarrow with a path filter to see individual locations.")
    return "\n".join(f"{l.path}:{l.line}  {l.enclosing_symbol}  | {l.text}"
                     for l in locs)
