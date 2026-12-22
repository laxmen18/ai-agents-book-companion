def extract_and_write(session, stores) -> list[str]:
    candidates = parse(ask(EXTRACT_PROMPT, render(session)).message.content)
    written = []
    for c in candidates:
        c = c.with_support(stores.count_prior_mentions(c))   # cross-session
        near = stores.semantic.find_similar(c, threshold=0.85)
        if near:
            resolve_against(c, near, stores)                 # section 29.3
            continue
        ok, why = should_write(c, stores)                    # section 28.5
        if not ok:
            stores.rejected.log(c, why)      # keep these; section 29.7.2
            continue
        written.append(stores.semantic.put(c))
    return written
