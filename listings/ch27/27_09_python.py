def render_scratchpad(sp: Scratchpad) -> str | None:
    if sp.is_empty():
        return None                       # section 26.5: emit it or do not
    parts = ["[Working notes. These survive compaction.]"]
    for name in ("plan", "findings", "blocked", "done"):
        body = sp.get(name)
        if body:
            parts.append(f"## {name}\n{body}")
    used, cap = sp.chars(), sp.cap
    if used > cap * 0.8:
        parts.append(f"[{used}/{cap} chars used. Consolidate `findings` "
                     f"before adding more.]")
    return "\n\n".join(parts)
