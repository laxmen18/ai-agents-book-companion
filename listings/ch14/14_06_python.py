INTENT = re.compile(r"\bI (?:should|will|need to) (?:call |use )?`?(\w+)`?")

def divergence(thought: str, calls: list[ToolCall]) -> str | None:
    m = INTENT.search(thought or "")
    if not m or not calls:
        return None
    stated, actual = m.group(1), calls[0].name
    if stated != actual and stated in KNOWN_TOOLS:
        return f"thought named {stated}, called {actual}"
    return None
