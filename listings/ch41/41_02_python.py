def independent(a: ToolCall, b: ToolCall, tools: ToolPlane) -> bool:
    """Conservative. A false negative costs latency; a false positive
    corrupts something."""
    if references(b.arguments, a.id) or references(a.arguments, b.id):
        return False                                   # dataflow, section 15.2.4
    if is_read(a, tools) and is_read(b, tools):
        return True                                    # always safe
    ra, rb = tools.resources_touched(a), tools.resources_touched(b)
    if ra is UNKNOWN or rb is UNKNOWN:
        return False                                   # unannotated tool: serialize
    return ra.isdisjoint(rb)
