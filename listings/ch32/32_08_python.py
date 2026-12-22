def should_decompose(node: Node, planner, depth: int, cfg) -> bool:
    if depth >= cfg.max_depth:
        return False                              # hard stop, section 32.5
    if node.est_steps <= cfg.primitive_step_threshold:
        return False                              # cheap check first
    probe = planner.decompose(node, dry_run=True) # one call, cached
    if len(probe) <= 1:
        return False                              # it is already atomic
    if _is_restatement(probe, node):
        return False                              # section 32.7's failure 4
    return True
