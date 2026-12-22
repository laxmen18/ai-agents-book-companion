def render_observation(tool: Tool, out: str) -> str:
    fmt = OUTPUT_FORMATS.get(tool.name, "text")     # yaml | json | text | code
    return (f"<tool_result tool=\"{tool.name}\" format=\"{fmt}\">\n"
            f"{out}\n"
            f"</tool_result>")
