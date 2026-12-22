@dataclass(frozen=True)
class ToolCompressor:
    kind: str                       # structural | extractive | abstractive
    fn: Callable[[str, int], str]
    recoverable: bool               # section 30.5.3

COMPRESSORS: dict[str, ToolCompressor] = {
    "run_tests":  ToolCompressor("extractive", keep_failures_and_summary, True),
    "grep":       ToolCompressor("structural", top_n_matches_with_context, True),
    "read_file":  ToolCompressor("structural", signatures_plus_target_body, True),
    "list_dir":   ToolCompressor("structural", elide_by_extension, True),
    "search_kb":  ToolCompressor("extractive", top_passages_only, True),
    "fetch_url":  ToolCompressor("abstractive", summarise_page, True),
}

def compress(tool_name: str, output: str, budget: int) -> str:
    c = COMPRESSORS.get(tool_name, DEFAULT)
    if count_tokens(output) <= budget:
        return output
    out = c.fn(output, budget)
    if c.recoverable:
        out += f"\n[compressed from {count_tokens(output)} tokens; " \
               f"full output: expand(\"{stash(output)}\")]"
    return out
