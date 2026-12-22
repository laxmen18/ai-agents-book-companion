def assemble_memory_block(mem: Memory, task: str, principal: str,
                          budget: int) -> str:
    always = render_profile(principal)       # section 28.7; tiny, stable, cached
    recalled = mem.recall(task=task, principal=principal,
                          budget_tokens=budget - len(always) // 4)
    if not recalled:
        return always                        # do NOT emit an empty block
    return always + "\n" + render_with_provenance(recalled)
