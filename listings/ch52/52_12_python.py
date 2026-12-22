def definition(self, symbol: str, path: str) -> str:
    lang = language_of(path)
    server = self.pool.get_or_start(lang)
    if not server.healthy:
        return grep_fallback(symbol, self.repo,
                             note=f"[{lang} language server unavailable; "
                                  f"this is a text search, not a symbol lookup]")
    return render(server.definition(symbol, path))
