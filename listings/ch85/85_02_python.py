def page_fingerprint(tree: AxTree) -> Counter:
    # Structure, not content: roles and stable labels, ignoring text that
    # changes per user or per day (names, dates, amounts).
    return Counter((n.role, normalise_label(n.name)) for n in tree.walk()
                   if n.role in STRUCTURAL_ROLES)

def drift(stored: Counter, live: Counter) -> float:
    inter = sum((stored & live).values())
    union = sum((stored | live).values())
    return 1.0 - inter / union if union else 0.0

def check_page(flow: FlowDef, step: str, tree: AxTree, alerts) -> None:
    d = drift(flow.fingerprints[step], page_fingerprint(tree))
    if d > flow.drift_threshold:                       # typically 0.3
        alerts.site_changed(flow.site, flow.name, step, d)
