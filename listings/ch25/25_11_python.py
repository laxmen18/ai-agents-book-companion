def skew_report(pinned: dict[str, dict], live: dict[str, dict]) -> dict:
    """Compare the definitions we evaluated against against what the
    server is offering now. Run this on every connection."""
    return {
        "vanished": sorted(set(pinned) - set(live)),      # prompts now lie
        "appeared": sorted(set(live) - set(pinned)),      # never evaluated
        "schema_changed": sorted(
            n for n in set(pinned) & set(live)
            if pinned[n]["inputSchema"] != live[n]["inputSchema"]),
        "description_changed": sorted(
            n for n in set(pinned) & set(live)
            if pinned[n]["description"] != live[n]["description"]),
    }
