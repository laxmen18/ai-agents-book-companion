def python_tool(kernel: Kernel) -> Tool:
    def handler(code: str) -> str:
        ex = kernel.run(code)
        parts = []
        if ex.stdout:
            parts.append(f"stdout:\n{ex.stdout}")
        if ex.new_bindings:
            parts.append("new variables:\n" +
                         "\n".join(ex.new_bindings.values()))
        if ex.error:
            parts.append(tool_error("python execution failed",
                                    because=ex.error,
                                    now_what="fix the code and re-run; "
                                             "variables from before the "
                                             "failure are still bound"))
        return "\n\n".join(parts) or "(no output, no new variables)"

    return Tool(name="python",
                description="Run Python in a persistent session. "
                            "Variables persist across calls.",
                schema={"type": "object",
                        "properties": {"code": {"type": "string"}},
                        "required": ["code"]},
                handler=handler)
