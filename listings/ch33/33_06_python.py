def beam_search(root, expand, score, width: int, depth: int):
    beams = [root]
    for d in range(depth):
        candidates = [c for b in beams for c in expand(b)]   # width * b calls
        if not candidates:
            break
        scored = score_batch(candidates, root.goal)          # ONE call
        beams = [c for _, c in sorted(scored, key=lambda r: -r[0])[:width]]
        if any(is_goal(b) for b in beams):
            return next(b for b in beams if is_goal(b))
    return max(beams, key=lambda b: score(b))
