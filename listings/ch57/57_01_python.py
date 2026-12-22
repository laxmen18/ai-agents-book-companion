PHASES = {
    Phase.RESEARCH: PhaseConfig(prompt=RESEARCH_PROMPT,
                                tools=["search", "fetch", "note"]),
    Phase.ANALYZE:  PhaseConfig(prompt=ANALYZE_PROMPT,
                                tools=["note", "compute", "read_notes"]),
    Phase.WRITE:    PhaseConfig(prompt=WRITE_PROMPT,
                                tools=["read_notes", "draft", "cite"]),
}
