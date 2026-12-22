SCRATCHPAD = Tool(
    name="update_scratchpad",
    description=(
        "Record progress, findings and the current plan. This survives "
        "compaction; the conversation does not. Write here whenever you "
        "establish something you will need later.\n"
        "Returns the full scratchpad after the update."),
    schema={"type": "object",
            "properties": {
                "section": {"type": "string",
                            "enum": ["plan", "findings", "blocked", "done"]},
                "content": {"type": "string", "maxLength": 2000}},
            "required": ["section", "content"],
            "additionalProperties": False},
    handler=_update_scratchpad)
